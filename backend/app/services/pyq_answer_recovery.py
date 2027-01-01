"""Textbook-Based AI Answer Recovery System for Learnova AI.

Root causes fixed:
1. Official SCERT textbooks (incl. 10th/11th/12th Tamil) previously had 0 rows in
   `textbook_chunks`, and TAU-Paalai Unicode glitches inside PDFs broke exact search.
2. Scikit-learn's default tokenizer shattered Tamil combining vowel signs.
3. PYQ questions carry their exam paper's dummy `chapter_id`, so chapter-locked RAG
   returned zero chunks for every PYQ.

This service:
- Indexes official textbook PDFs cleanly into `textbook_chunks` with column-aware
  extraction + `repair_tau_unicode_tamil()` (idempotent, preserves page & PDF IDs).
- Retrieves top-k textbook passages using Tamil-Unicode-safe hybrid TF-IDF + phrase
  boosting (cross-chapter inside the subject, and cross-standard fallback for Tamil/
  English language subjects when the primary standard has no strong hit).
- Solves unanswered PYQs strictly grounded in retrieved textbook content using the
  configured AI provider(s) with automatic Groq model rotation on HTTP 429.
- Assigns honest provenance labels:
    * "Textbook verified" — only when deterministic quote/token verification matches
      the retrieved official textbook chunk!
    * "AI-generated suggested answer" — textbook-informed AI answer without verbatim
      textbook quote proof (NEVER labeled Officially verified!).
    * "Needs Review" — conflicting or low-confidence evidence.
    * "Answer unavailable" — insufficient evidence (never invents an answer!).
- Supports resumable batch recovery (10, 25, 50) persisted to `pyq_recovery_state.json`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import fitz  # PyMuPDF
import httpx
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import BACKEND_ROOT, settings
from app.database import SessionLocal
from app.models import Chapter, PDFDocument, Question, TextbookChunk
from app.services.answer_retrieval import (
    LABEL_AI_ASSISTED,
    LABEL_CROSS_CHECKED,
    LABEL_EDU_SOURCE,
    LABEL_NEEDS_REVIEW,
    LABEL_OFFICIAL,
    LABEL_TEXTBOOK_VERIFIED,
    LABEL_UNVERIFIED,
    upsert_question_answer,
)
from app.services.rag_engine import (
    _is_gemini_in_cooldown,
    _mark_gemini_quota_exhausted,
    _tamil_prefix_stem,
    get_secondary_provider_info,
    has_ai_credentials,
    has_secondary_ai_configured,
    retrieve_relevant_chunks,
    tokenize_educational_text,
)
from app.services.tamil_encoding import decode_pdf_page_with_fonts, repair_tau_unicode_tamil

logger = logging.getLogger(__name__)

RECOVERY_STATE_FILE = BACKEND_ROOT / "data" / "pyq_recovery_state.json"

_LOCK = threading.Lock()
_RUNNING = False
_PAUSE_REQUESTED = False
_GROQ_MODEL_ROTATION = (
    "openai/gpt-oss-120b",
    "qwen/qwen3.8-27b",
    "openai/gpt-oss-20b",
)
_EXHAUSTED_GROQ_MODELS: dict[str, float] = {}

_PROTECTED_LABELS = (
    LABEL_OFFICIAL,
    LABEL_TEXTBOOK_VERIFIED,
    LABEL_EDU_SOURCE,
    LABEL_CROSS_CHECKED,
    "Verified Official",
    "Verified Educational Source",
    "Official Answer Key",
    "Textbook Verified Answer",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_state() -> dict:
    return {
        "status": "idle",
        "batch_size": 10,
        "filters": {"standard": "", "medium": "", "subject": ""},
        "processed": 0,
        "textbook_verified": 0,
        "ai_generated": 0,
        "needs_review": 0,
        "unavailable": 0,
        "failed": 0,
        "skipped": 0,
        "pending_ids": [],
        "failed_ids": [],
        "current_question_id": None,
        "last_error": "",
        "recent": [],
        "started_at": None,
        "updated_at": None,
        "finished_at": None,
    }


def load_recovery_state() -> dict:
    if RECOVERY_STATE_FILE.exists():
        try:
            d = json.loads(RECOVERY_STATE_FILE.read_text("utf-8"))
            st = _default_state()
            st.update(d)
            return st
        except Exception:
            pass
    return _default_state()


def save_recovery_state(state: dict) -> None:
    state["updated_at"] = _now_iso()
    RECOVERY_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = RECOVERY_STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(RECOVERY_STATE_FILE)


def index_textbook_pdf_chunks(
    db: Session,
    pdf_doc: PDFDocument,
    chunk_size: int = 1100,
    overlap: int = 200,
    force: bool = False,
) -> int:
    """Extract, TAU-repair, and index a textbook PDF's pages into `textbook_chunks` (idempotent)."""
    existing = db.query(TextbookChunk).filter(TextbookChunk.pdf_id == pdf_doc.id).count()
    if existing > 0 and not force:
        return 0
    if not pdf_doc.stored_path or not os.path.exists(pdf_doc.stored_path):
        return 0

    if force and existing > 0:
        db.query(TextbookChunk).filter(TextbookChunk.pdf_id == pdf_doc.id).delete()
        db.flush()

    chapters = (
        db.query(Chapter)
        .filter(Chapter.pdf_id == pdf_doc.id)
        .order_by(Chapter.pdf_page.asc(), Chapter.chapter_number.asc())
        .all()
    )

    def _chapter_for_page(pno: int) -> Optional[Chapter]:
        chosen = None
        for ch in chapters:
            sp = ch.pdf_page or 1
            if sp <= pno:
                chosen = ch
            else:
                break
        return chosen or (chapters[0] if chapters else None)

    doc = fitz.open(pdf_doc.stored_path)
    inserted = 0
    chunk_idx = 0
    try:
        for p_idx in range(len(doc)):
            pno = p_idx + 1
            try:
                page_txt, _ = decode_pdf_page_with_fonts(doc[p_idx])
            except Exception:
                page_txt = doc[p_idx].get_text("text") or ""
            if not page_txt.strip():
                continue
            # CRITICAL FIX: repair InDesign TAU-Paalai double-pulli & stray circumfix letters!
            repaired, _ = repair_tau_unicode_tamil(page_txt)
            # Clean stray PDF control chars & excessive whitespace while preserving sentence structure
            repaired = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]+", " ", repaired)
            # Also repair specific stray 'I' or '' inside Tamil vowel ொ/ோ seen in TN SCERT Tamil PDFs
            repaired = re.sub(r"(?<=[\u0B80-\u0BFF])[I\uFFFD](?=[\u0BBE-\u0BCC])", "", repaired)
            repaired = re.sub(r"\u0BCD{2,}", "\u0BCD", repaired)
            repaired = re.sub(r"[ \t]+", " ", repaired).strip()
            if len(repaired) < 40:
                continue

            ch = _chapter_for_page(pno)
            pos = 0
            while pos < len(repaired):
                piece = repaired[pos:pos + chunk_size].strip()
                if len(piece) >= 40:
                    tc = TextbookChunk(
                        pdf_id=pdf_doc.id,
                        chapter_id=ch.id if ch else None,
                        board=pdf_doc.board,
                        standard=pdf_doc.standard,
                        medium=pdf_doc.medium,
                        subject=pdf_doc.subject,
                        chapter_number=(ch.chapter_number if ch else 1),
                        chunk_index=chunk_idx,
                        topic=f"p.{pno} | {(ch.chapter_name[:90] if ch and ch.chapter_name else pdf_doc.subject)}",
                        content=piece,
                    )
                    db.add(tc)
                    inserted += 1
                    chunk_idx += 1
                if pos + chunk_size >= len(repaired):
                    break
                pos += max(200, chunk_size - overlap)
        db.commit()
    finally:
        doc.close()
    return inserted


def _clean_question_tail_noise(qtxt: str) -> str:
    """Trim glued section headers like 'பிரிவு - 2 குறிப்பு : எவையேனும் இரண்டனுக்...' when sending prompt to solver."""
    s = (qtxt or "").strip()
    s = re.sub(r"\s*பிரிவு\s*[-–]\s*\d+\s*குறிப்பு\s*:.*$", "", s).strip()
    return s or (qtxt or "").strip()


def _parse_options_dict(opts_raw) -> dict:
    if isinstance(opts_raw, dict):
        return opts_raw
    if not opts_raw:
        return {}
    try:
        o = json.loads(opts_raw)
        return o if isinstance(o, dict) else {}
    except Exception:
        return {}


def _build_recovery_prompts(q: Question, chunks: list[TextbookChunk], pdf_names: dict[int, str]) -> tuple[str, str, bool]:
    """Build strict textbook-grounded prompt respecting question type, marks, and Tamil language rules."""
    subj_low = (q.subject or "").strip().lower()
    is_tamil = (
        subj_low == "tamil"
        or (q.medium or "").lower() == "tamil"
        or len(re.findall(r"[\u0B80-\u0BFF]", q.question_text or "")) >= 6
    )
    q_clean = _clean_question_tail_noise(q.question_text or "")
    opts = _parse_options_dict(q.options)
    marks = int(q.marks or 1)
    qtype = q.question_type or "1_mark"

    ctx_blocks = []
    for i, c in enumerate(chunks, 1):
        fname = pdf_names.get(c.pdf_id, f"PDF#{c.pdf_id}")
        p_lbl = re.match(r"^(p\.\d+)", c.topic or "")
        pg_txt = f"Page {p_lbl.group(1)[2:]}" if p_lbl else (c.topic or f"Ch {c.chapter_number}")
        ctx_blocks.append(f"[SOURCE {i}: {fname}, {pg_txt}]\n{c.content}")
    ctx_str = "\n\n".join(ctx_blocks) if ctx_blocks else "(No matching textbook passage found.)"

    if is_tamil:
        lang_rule = (
            "Write 'correct_answer' and 'explanation' in pure, grammatically correct UTF-8 Tamil Unicode "
            "using exact Tamil Nadu Samacheer Kalvi textbook terminology. Avoid unnecessary English translations."
        )
    else:
        lang_rule = "Write clear, grammatically correct English aligned with Tamil Nadu Samacheer Kalvi syllabus."

    marks_rule = {
        1: "1 mark: concise, direct, exact answer.",
        2: "2 marks: two clear relevant points or a concise accurate short explanation.",
        3: "3 marks: three clear relevant points or a complete short explanation.",
        5: "5 marks: well-structured detailed explanation with textbook points/headings.",
    }.get(marks, f"{marks} marks: match answer depth proportionally to {marks} mark(s).")

    opt_block = ""
    if qtype == "MCQ" and opts:
        opt_lines = [f"  {k}. {v}" for k, v in sorted(opts.items())]
        opt_block = "\nOptions:\n" + "\n".join(opt_lines) + (
            "\nMCQ RULE: Verify all options against the textbook passage! "
            "'correct_answer' MUST be ONLY the single letter A, B, C, or D."
        )

    sys_prompt = (
        "You are an expert Tamil Nadu State Board (Samacheer Kalvi) Textbook Answer Verifier.\n"
        "Use the provided OFFICIAL TEXTBOOK SOURCES first. Do NOT invent facts, names, dates, or literary works.\n"
        "If the textbook sources directly answer the question, quote a short exact supporting phrase in 'evidence_quote', "
        "set 'supported_by_textbook': true, and cite 'source_index' (1-based).\n"
        "If the question is a standard grammar rule (e.g., இலக்கணக் குறிப்பு like உருவகம், உவமைத்தொகை) or "
        "the passage does not contain the exact sentence, answer accurately only if certain and set 'supported_by_textbook': false.\n"
        "If evidence is genuinely insufficient or ambiguous, return 'correct_answer': '', 'supported_by_textbook': false, 'confidence': 0.0.\n"
        f"{lang_rule}\n{marks_rule}\n"
        "Return STRICT JSON with keys: "
        '{"correct_answer": str, "explanation": str, "evidence_quote": str, '
        '"source_index": int, "supported_by_textbook": bool, "confidence": float}'
    )

    user_prompt = (
        f"Board: Tamil Nadu State Board | Standard: {q.standard} | Medium: {q.medium} | Subject: {q.subject} | "
        f"Type: {qtype} | Marks: {marks} | Exam Year: {q.exam_year or 'Textbook'}\n"
        f"Question: {q_clean}{opt_block}\n\n"
        f"=== RETRIEVED OFFICIAL TEXTBOOK PASSAGES ===\n{ctx_str}"
    )
    return sys_prompt, user_prompt, is_tamil


def _call_solver_with_rotation(sys_prompt: str, user_prompt: str) -> tuple[Optional[dict], str, str]:
    """Try Gemini (if not in cooldown), then rotate across Groq models on HTTP 429."""
    # 1. Primary Gemini
    if settings.AI_PROVIDER.lower() == "gemini" and has_ai_credentials() and not _is_gemini_in_cooldown():
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": f"{sys_prompt}\n\n{user_prompt}"}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        }
        try:
            r = httpx.post(url, headers={"x-goog-api-key": settings.GEMINI_API_KEY}, json=payload, timeout=45.0)
            if r.status_code == 200:
                txt = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(txt), f"gemini:{settings.GEMINI_MODEL}", ""
            if r.status_code == 429 or "RESOURCE_EXHAUSTED" in r.text:
                _mark_gemini_quota_exhausted("HTTP 429 during PYQ recovery")
        except Exception as exc:
            logger.debug("Gemini PYQ recovery error: %s", type(exc).__name__)

    # 2. Secondary OpenAI-compatible provider (with Groq model rotation!)
    sec = get_secondary_provider_info()
    if not sec:
        return None, "", "No active AI provider available (Gemini quota exhausted; no secondary provider configured)."

    url = f"{sec['base_url']}/chat/completions"
    headers = {"Authorization": f"Bearer {sec['api_key']}"} if sec["api_key"] else {}

    candidate_models = [sec["model"]]
    if sec["provider"] == "groq":
        for m in _GROQ_MODEL_ROTATION:
            if m not in candidate_models:
                candidate_models.append(m)

    now_m = time.monotonic()
    last_err = ""
    for mdl in candidate_models:
        if now_m < _EXHAUSTED_GROQ_MODELS.get(mdl, 0.0):
            continue
        payload = {
            "model": mdl,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        backoff = 3.0
        for attempt in range(2):
            try:
                r = httpx.post(url, headers=headers, json=payload, timeout=45.0)
                if r.status_code == 200:
                    raw = r.json()["choices"][0]["message"]["content"]
                    return json.loads(raw), f"{sec['provider']}:{mdl}", ""
                if r.status_code == 429:
                    rem = r.headers.get("x-ratelimit-remaining-requests", "")
                    if rem == "0":
                        _EXHAUSTED_GROQ_MODELS[mdl] = time.monotonic() + 3600
                        last_err = f"{mdl} daily quota exhausted (429)"
                        break
                    if attempt == 0:
                        time.sleep(backoff)
                        backoff *= 2
                        continue
                    last_err = f"{mdl} rate limited (429)"
                    break
                last_err = f"{mdl} HTTP {r.status_code}"
                break
            except json.JSONDecodeError:
                last_err = f"{mdl} invalid JSON"
                break
            except Exception as exc:
                last_err = f"{mdl} {type(exc).__name__}"
                break
    return None, "", last_err or "All configured models rate-limited."


def _verify_textbook_grounding(
    ans_text: str,
    evidence_quote: str,
    supported_flag: bool,
    chunks: list[TextbookChunk],
    q: Question,
    confidence: float,
    is_tamil: bool,
) -> tuple[str, str]:
    """Deterministically verify answer against retrieved textbook chunks & assign honest status label."""
    if not ans_text or not ans_text.strip():
        return LABEL_UNVERIFIED, "empty_answer"

    # Reject corrupted Unicode / replacement chars
    if "\ufffd" in ans_text or re.search(r"[\ue000-\uf8ff]", ans_text):
        return LABEL_NEEDS_REVIEW, "corrupted_glyph_in_answer"

    # Tamil questions must produce valid Tamil Unicode
    if is_tamil and not q.is_math and q.question_type != "MCQ":
        ta_cnt = len(re.findall(r"[\u0B80-\u0BFF]", ans_text))
        en_cnt = len(re.findall(r"[A-Za-z]", ans_text))
        if ta_cnt < 4 and en_cnt > 12:
            return LABEL_NEEDS_REVIEW, "expected_tamil_got_english"

    opts = _parse_options_dict(q.options)
    if q.question_type == "MCQ":
        m = re.match(r"^\(?([A-Da-d])\)?(?:[\.\)\s]|$)", ans_text.strip())
        if not m:
            return LABEL_NEEDS_REVIEW, "invalid_mcq_letter"
        letter = m.group(1).upper()
        if opts and letter not in opts:
            return LABEL_NEEDS_REVIEW, "mcq_letter_not_in_options"

    if not chunks:
        return (LABEL_AI_ASSISTED if confidence >= 0.65 else LABEL_NEEDS_REVIEW), "no_textbook_chunks"

    corpus = " ".join((c.content or "") for c in chunks)
    corpus_low = re.sub(r"\s+", " ", corpus.lower())

    # Verify verbatim/stemmed evidence quote overlap against actual textbook chunk
    quote_ok = False
    eq = re.sub(r"\s+", " ", (evidence_quote or "")).strip()
    if len(eq) >= 6:
        if eq.lower() in corpus_low:
            quote_ok = True
        else:
            q_stems = {_tamil_prefix_stem(t) for t in tokenize_educational_text(eq)}
            c_stems = {_tamil_prefix_stem(t) for t in tokenize_educational_text(corpus)}
            if q_stems and len(q_stems & c_stems) / len(q_stems) >= 0.65:
                quote_ok = True

    # For MCQs, also confirm the chosen option text appears in the retrieved textbook chunks
    if q.question_type == "MCQ" and opts:
        letter = re.match(r"^\(?([A-Da-d])", ans_text.strip()).group(1).upper()
        opt_val = str(opts.get(letter, "")).strip()
        opt_stems = {_tamil_prefix_stem(t) for t in tokenize_educational_text(opt_val)}
        c_stems = {_tamil_prefix_stem(t) for t in tokenize_educational_text(corpus)}
        opt_in_tb = bool(opt_val and (opt_val.lower() in corpus_low or (opt_stems and opt_stems.issubset(c_stems))))
        if supported_flag and (quote_ok or opt_in_tb) and confidence >= 0.7:
            return LABEL_TEXTBOOK_VERIFIED, "mcq_grounded_in_textbook"
        if opt_in_tb or quote_ok:
            return LABEL_TEXTBOOK_VERIFIED if confidence >= 0.65 else LABEL_AI_ASSISTED, "mcq_partial_grounding"
        return (LABEL_AI_ASSISTED if confidence >= 0.6 else LABEL_NEEDS_REVIEW), "mcq_ungrounded_in_chunk"

    if supported_flag and quote_ok and confidence >= 0.68:
        return LABEL_TEXTBOOK_VERIFIED, "quote_verified_in_textbook"
    if confidence >= 0.6:
        return LABEL_AI_ASSISTED, "ai_with_textbook_context"
    return LABEL_NEEDS_REVIEW, "low_confidence_or_conflicting"


def recover_single_pyq(db: Session, q: Question, dry_run: bool = False) -> dict:
    """Retrieve official textbook passages, solve, verify grounding, and save honest provenance status."""
    if (q.verification_status or "") in _PROTECTED_LABELS:
        return {"question_id": q.id, "status": "skipped_protected", "label": q.verification_status}

    opts = _parse_options_dict(q.options)
    search_query = _clean_question_tail_noise(q.question_text or "")
    if q.question_type == "MCQ" and opts:
        search_query += " " + " ".join(str(v) for v in opts.values() if v)

    chunks = retrieve_relevant_chunks(
        db=db,
        board=q.board,
        standard=q.standard,
        medium=q.medium,
        subject=q.subject,
        query=search_query,
        chapter_id=None,  # CRITICAL FIX: never lock PYQs to exam paper's dummy chapter_id!
        top_k=5,
        allow_cross_chapter=True,
        allow_cross_standard_language_fallback=True,
    )

    pdf_ids = list({c.pdf_id for c in chunks})
    pdf_docs = {
        p.id: p for p in (db.query(PDFDocument).filter(PDFDocument.id.in_(pdf_ids)).all() if pdf_ids else [])
    }
    pdf_names = {pid: p.filename for pid, p in pdf_docs.items()}

    sys_p, usr_p, is_tamil = _build_recovery_prompts(q, chunks, pdf_names)
    parsed, provider_tag, err = _call_solver_with_rotation(sys_p, usr_p)
    if not parsed:
        return {"question_id": q.id, "status": "failed", "error": err, "chunks_found": len(chunks)}

    ans_raw = str(parsed.get("correct_answer") or "").strip()
    expl = str(parsed.get("explanation") or "").strip()
    ev_quote = str(parsed.get("evidence_quote") or "").strip()
    supported = bool(parsed.get("supported_by_textbook"))
    try:
        conf = float(parsed.get("confidence", 0.5))
    except Exception:
        conf = 0.5
    try:
        src_idx = int(parsed.get("source_index", 1))
    except Exception:
        src_idx = 1

    # Normalize MCQ answer to single letter A-D
    if q.question_type == "MCQ" and ans_raw:
        m = re.match(r"^\(?([A-Da-d])\)?(?:[\.\)\s]|$)", ans_raw)
        if m:
            ans_raw = m.group(1).upper()

    ver_label, reason = _verify_textbook_grounding(ans_raw, ev_quote, supported, chunks, q, conf, is_tamil)

    # Identify cited official textbook chunk with exact page, chapter, and supporting excerpt
    cited_chunk = chunks[src_idx - 1] if (chunks and 1 <= src_idx <= len(chunks)) else (chunks[0] if chunks else None)
    cited_pdf = pdf_docs.get(cited_chunk.pdf_id) if cited_chunk else None
    cited_pg = ""
    cited_pg_num: Optional[int] = None
    cited_ch_name = ""
    cited_ch_num: Optional[int] = None
    if cited_chunk:
        pm = re.match(r"^p\.(\d+)\s*(?:\|\s*(.*))?$", cited_chunk.topic or "")
        if pm:
            cited_pg_num = int(pm.group(1))
            cited_pg = f"p.{cited_pg_num}"
            cited_ch_name = (pm.group(2) or "").strip()
        else:
            cited_pg = f"Ch {cited_chunk.chapter_number}"
            cited_ch_name = (cited_chunk.topic or "").strip()
        cited_ch_num = cited_chunk.chapter_number
    cited_ref = f"{cited_pdf.filename}, {cited_pg}" if (cited_pdf and cited_chunk) else ""
    excerpt_to_save = (ev_quote or (cited_chunk.content[:320].strip() if cited_chunk else "")).strip()

    if ver_label == LABEL_UNVERIFIED:
        return {"question_id": q.id, "status": "unavailable", "label": LABEL_UNVERIFIED, "reason": reason, "chunks_found": len(chunks)}

    full_expl = expl
    if ev_quote and ev_quote not in full_expl:
        full_expl = f"{expl}\n\nபாடநூல் ஆதாரம் ({cited_ref}): \"{ev_quote}\"" if is_tamil and cited_ref else (
            f"{expl}\n\nTextbook reference ({cited_ref}): \"{ev_quote}\"" if cited_ref else expl
        )

    src_type = "textbook_verified" if ver_label == LABEL_TEXTBOOK_VERIFIED else ("ai_assisted" if ver_label == LABEL_AI_ASSISTED else "needs_review")
    src_label = (
        f"SCERT Textbook ({cited_ref}) — verified via {provider_tag}"
        if ver_label == LABEL_TEXTBOOK_VERIFIED and cited_ref
        else f"{ver_label} ({provider_tag}{', ' + cited_ref if cited_ref else ''})"
    )

    if not dry_run:
        upsert_question_answer(
            db=db,
            question=q,
            answer_text=ans_raw,
            explanation=full_expl,
            marking_scheme="",
            answer_source_type=src_type,
            answer_source_url=(cited_pdf.source_url if cited_pdf else None),
            answer_source_label=src_label,
            verification_status=ver_label,
            extraction_confidence=round(min(0.95, max(0.3, conf)), 2),
            match_method=f"pyq_textbook_rag_{reason}",
            is_approved=(True if ver_label == LABEL_TEXTBOOK_VERIFIED else None),
            log_status="ok",
            log_details=f"PYQ recovery ({ver_label}, {reason}, {provider_tag}, ref={cited_ref}).",
            textbook_name=(cited_pdf.filename if cited_pdf else ""),
            source_chapter_name=cited_ch_name,
            source_chapter_number=cited_ch_num,
            source_page=cited_pg_num,
            source_excerpt=excerpt_to_save,
            commit=True,
        )

    return {
        "question_id": q.id,
        "status": "ok",
        "label": ver_label,
        "reason": reason,
        "provider": provider_tag,
        "correct_answer": ans_raw,
        "explanation": full_expl[:260],
        "evidence_quote": ev_quote[:180],
        "source_ref": cited_ref,
        "confidence": conf,
        "chunks_found": len(chunks),
    }


def get_eligible_pyq_query(db: Session, standard: str = "", medium: str = "", subject: str = ""):
    q = db.query(Question).filter(
        Question.generated_for_student_id.is_(None),
        Question.question_category == "previous_year",
        Question.verification_status.notin_(_PROTECTED_LABELS),
        or_(
            Question.verification_status.in_([LABEL_UNVERIFIED, LABEL_NEEDS_REVIEW, "Unverified"]),
            Question.correct_answer.is_(None),
            func.trim(Question.correct_answer) == "",
        ),
        ~func.coalesce(Question.extraction_issues, "").contains("incomplete_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("duplicate_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("short_fragment_review"),
    )
    if standard:
        q = q.filter(Question.standard == standard)
    if medium:
        q = q.filter(Question.medium == medium)
    if subject:
        q = q.filter(func.lower(Question.subject) == subject.strip().lower())
    return q


def run_pyq_recovery_batch(
    batch_size: int = 10,
    standard: str = "",
    medium: str = "",
    subject: str = "",
    question_ids: Optional[list[int]] = None,
    resume: bool = False,
    delay_seconds: float = 2.5,
) -> dict:
    """Resumable batch recovery for unanswered PYQs (supports 10, 25, 50 or explicit IDs)."""
    global _RUNNING, _PAUSE_REQUESTED
    with _LOCK:
        if _RUNNING:
            return {"started": False, "message": "PYQ recovery is already running."}
        _RUNNING = True
        _PAUSE_REQUESTED = False

    db = SessionLocal()
    try:
        state = load_recovery_state()
        if resume and state.get("pending_ids"):
            target_ids = list(state["pending_ids"])
        elif question_ids:
            target_ids = list(question_ids)
        else:
            q = get_eligible_pyq_query(db, standard=standard, medium=medium, subject=subject)
            target_ids = [r[0] for r in q.order_by(Question.id).limit(max(1, min(500, int(batch_size)))).with_entities(Question.id).all()]

        state.update({
            "status": "running",
            "batch_size": batch_size,
            "filters": {"standard": standard, "medium": medium, "subject": subject},
            "pending_ids": list(target_ids),
            "last_error": "",
            "finished_at": None,
        })
        if not resume:
            state.update({
                "processed": 0, "textbook_verified": 0, "ai_generated": 0,
                "needs_review": 0, "unavailable": 0, "failed": 0, "skipped": 0,
                "recent": [], "started_at": _now_iso(),
            })
        save_recovery_state(state)

        for idx, qid in enumerate(list(target_ids)):
            if _PAUSE_REQUESTED:
                state["status"] = "paused"
                save_recovery_state(state)
                break
            q_obj = db.get(Question, qid)
            if not q_obj:
                state["skipped"] += 1
                state["pending_ids"] = [x for x in state["pending_ids"] if x != qid]
                save_recovery_state(state)
                continue

            state["current_question_id"] = qid
            save_recovery_state(state)
            res = recover_single_pyq(db, q_obj)
            state["processed"] += 1
            st_tag = res.get("status")
            lbl = res.get("label", "")
            if st_tag == "skipped_protected":
                state["skipped"] += 1
            elif st_tag == "failed":
                state["failed"] += 1
                state["last_error"] = f"Q#{qid}: {res.get('error', '')}"
                if qid not in state["failed_ids"]:
                    state["failed_ids"].append(qid)
                if "quota" in str(res.get("error", "")).lower() or "429" in str(res.get("error", "")):
                    state["status"] = "quota_paused"
                    save_recovery_state(state)
                    break
            elif lbl == LABEL_TEXTBOOK_VERIFIED:
                state["textbook_verified"] += 1
            elif lbl == LABEL_AI_ASSISTED:
                state["ai_generated"] += 1
            elif lbl == LABEL_NEEDS_REVIEW:
                state["needs_review"] += 1
            else:
                state["unavailable"] += 1

            state["pending_ids"] = [x for x in state["pending_ids"] if x != qid]
            recent = state.get("recent") or []
            recent.insert(0, {k: res.get(k) for k in ("question_id", "status", "label", "provider", "source_ref", "confidence")})
            state["recent"] = recent[:20]
            save_recovery_state(state)

            if idx < len(target_ids) - 1 and delay_seconds > 0 and not _PAUSE_REQUESTED:
                time.sleep(delay_seconds)
        else:
            state["status"] = "completed"
            state["current_question_id"] = None
            state["finished_at"] = _now_iso()
            save_recovery_state(state)
        return state
    finally:
        db.close()
        with _LOCK:
            _RUNNING = False


def pause_pyq_recovery() -> dict:
    global _PAUSE_REQUESTED
    _PAUSE_REQUESTED = True
    st = load_recovery_state()
    if not _RUNNING:
        st["status"] = "paused"
        save_recovery_state(st)
    return {"ok": True, "message": "Pause requested."}
