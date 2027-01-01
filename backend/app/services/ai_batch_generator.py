"""Controlled, validated, resumable Gemini AI batch answer generator for Learnova AI.

- Uses the verified model configured in backend/.env (never prints or leaks API keys!).
- Preserves ALL Officially verified / Teacher/guide verified / Multiple-source cross-checked answers.
- Saves every validated answer immediately in SQLite (questions + question_answers stay 100% synced).
- Handles HTTP 429 with rate limiting, exponential backoff, and graceful pause/resume.
- Never saves placeholder text, refusals, truncated stubs, wrong-language text, or invalid MCQ letters.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import httpx
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import BACKEND_ROOT, settings
from app.database import SessionLocal
from app.models import Question, QuestionAnswer
from app.services.answer_retrieval import (
    LABEL_AI_ASSISTED,
    LABEL_CROSS_CHECKED,
    LABEL_EDU_SOURCE,
    LABEL_OFFICIAL,
    LABEL_PENDING,
    LABEL_UNVERIFIED,
    upsert_question_answer,
    validate_answer_for_question,
)
from app.services.rag_engine import (
    _is_gemini_in_cooldown,
    _mark_gemini_quota_exhausted,
    get_ai_quota_status,
    get_secondary_provider_info,
    has_ai_credentials,
    has_secondary_ai_configured,
    is_ai_temporarily_unavailable,
    retrieve_relevant_chunks,
)

logger = logging.getLogger(__name__)

STATE_FILE = BACKEND_ROOT / "data" / "ai_batch_state.json"

_LOCK = threading.Lock()
_PAUSE_REQUESTED = False
_RUNNING = False
_WORKER_THREAD: Optional[threading.Thread] = None

_PROTECTED_STATUSES = (
    LABEL_OFFICIAL,
    LABEL_EDU_SOURCE,
    LABEL_CROSS_CHECKED,
    "Verified Official",
    "Verified Educational Source",
    "Official Answer Key",
    "Textbook Verified Answer",
)

_PLACEHOLDER_RE = re.compile(
    r"(?:answer\s+(?:not|un)available|not\s+available\s+in|cannot\s+answer|unable\s+to\s+determine|"
    r"i\s+don'?t\s+know|lorem\s+ipsum|insert\s+answer|placeholder|no\s+answer\s+key)",
    re.I,
)

_MIN_DEPTH_BY_MARKS = {
    1: 1,
    2: 24,
    3: 45,
    4: 70,
    5: 90,
    6: 110,
    7: 130,
    8: 150,
    10: 180,
    14: 240,
}

_SUBJECT_GUIDANCE = {
    "mathematics": "Put the complete step-by-step formula, substitution, intermediate steps, and final numerical/algebraic result in 'correct_answer' (and summarize key rules/checks in 'explanation'). Double-check arithmetic.",
    "business mathematics and statistics": "Put the complete step-by-step formula, substitution, calculations, and final result in 'correct_answer'.",
    "physics": "Put the governing formula, given values (converted to SI units), step-by-step calculation, and final value with unit in 'correct_answer' (plus conceptual reasoning in 'explanation').",
    "chemistry": "Include balanced chemical equations with proper notation (subscripts/states), IUPAC/chemical names, conditions, and clear conceptual steps.",
    "bio-chemistry": "Use accurate biochemical terminology, structures/pathways/reactions where relevant, and explain biological functions clearly.",
    "biology": "Use accurate scientific terminology, explain processes/structures/functions clearly in bullet points.",
    "botany": "Use accurate botanical terminology, taxonomic names where relevant, and structured explanations.",
    "zoology": "Use accurate zoological terminology, anatomy/physiology functions, and structured points.",
    "bio-botany": "Use accurate botanical terminology, cycles/structures, and concise point-wise explanations.",
    "bio-zoology": "Use accurate zoological terminology, organ/process functions, and concise point-wise explanations.",
    "science": "Use accurate TN Samacheer Kalvi Science concepts; include formulas, units, balanced equations, or scientific terms as appropriate.",
    "english": "Provide grammatically accurate English answers. For grammar/word-formation/speech questions, give the exact transformed answer and a brief rule explanation.",
    "tamil": "Write grammatically correct, natural UTF-8 Tamil Unicode (never Bamini/Vanavil). Do not split words incorrectly or add broken characters.",
    "history": "Provide syllabus-accurate historical explanations with exact dates, key leaders, causes, events, and consequences where relevant.",
    "geography": "Provide syllabus-accurate geographical explanations with definitions, locations, factors, examples, and classifications.",
    "social science": "Provide syllabus-accurate definitions, dates, causes, effects, and examples matching the TN 10th Social Science syllabus.",
    "economics": "Include precise economic definitions, formulas/laws, diagrams-in-words if relevant, and structured bullet points.",
    "commerce": "Include clear business definitions, legal/statutory points, features, and numbered bullet points.",
    "accountancy": "Show proper accounting rules, journal/ledger format or step-by-step calculations, and exact numerical totals.",
    "computer science": "Provide concise accurate programming/CS definitions, clean syntax/code examples where needed, and expected outputs.",
    "computer applications": "Provide accurate software/web/database definitions, syntax/steps, and practical examples.",
}

_MARKS_DEPTH_GUIDE = {
    1: "1 mark: Give a direct, exact, concise answer (1 sentence or exact option/value).",
    2: "2 marks: Give 2 clear, relevant points or a concise focused explanation (2-3 lines).",
    3: "3 marks: Give 3 distinct meaningful points or a complete short explanation with formula/equation if needed.",
    4: "4 marks: Give 4 clear structured points with examples/equations as relevant.",
    5: "5 marks: Give a detailed, well-structured answer with short headings/numbered points, formulas/equations/dates/examples as appropriate.",
    6: "6 marks: Give a thorough structured answer covering all required sub-points/derivations.",
    7: "7 marks: Give an expanded structured explanation with key points, examples, and equations/dates.",
    8: "8 marks: Give a comprehensive structured answer with clear headings, key arguments, dates/examples, and conclusion.",
    10: "10 marks: Give a complete structured long answer with headings, detailed explanations, equations/examples, and summary.",
    14: "14 marks: Give a comprehensive essay-length structured answer with clear headings, thorough explanations, examples, and text-diagram description where helpful.",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _default_state() -> dict:
    return {
        "status": "idle",  # idle | running | paused | completed | quota_paused | failed
        "mode": "batch",
        "filters": {"standard": "", "medium": "", "subject": "", "chapter_id": None},
        "target_limit": 0,
        "processed": 0,
        "generated_ok": 0,
        "retried_ok": 0,
        "failed_count": 0,
        "skipped_count": 0,
        "pending_ids": [],
        "failed_ids": [],
        "current_question_id": None,
        "current_label": "",
        "last_error": "",
        "recent_generated": [],
        "started_at": None,
        "updated_at": None,
        "finished_at": None,
    }


def _load_state() -> dict:
    if STATE_FILE.exists():
        try:
            data = json.loads(STATE_FILE.read_text("utf-8"))
            st = _default_state()
            st.update(data)
            return st
        except Exception:
            pass
    return _default_state()


def _save_state(state: dict) -> None:
    state["updated_at"] = _now_iso()
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def get_eligible_unanswered_query(
    db: Session,
    standard: str = "",
    medium: str = "",
    subject: str = "",
    chapter_id: Optional[int] = None,
):
    """Return SQLAlchemy query for eligible unanswered questions (never overwrites verified answers!)."""
    q = db.query(Question).filter(
        Question.generated_for_student_id.is_(None),
        Question.verification_status.notin_(_PROTECTED_STATUSES),
        or_(
            Question.verification_status == LABEL_UNVERIFIED,
            Question.verification_status == "Unverified",
            Question.correct_answer.is_(None),
            func.trim(Question.correct_answer) == "",
        ),
        Question.question_type != "grammar_note",
        func.coalesce(Question.encoding_status, "valid") != "needs_review",
        ~func.coalesce(Question.extraction_issues, "").contains("incomplete_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("duplicate_mcq_options"),
        ~func.coalesce(Question.extraction_issues, "").contains("short_fragment_review"),
        Question.subject != "General",
        func.length(func.trim(func.coalesce(Question.question_text, ""))) >= 10,
    )
    if standard:
        q = q.filter(Question.standard == standard)
    if medium:
        q = q.filter(Question.medium == medium)
    if subject:
        q = q.filter(func.lower(Question.subject) == subject.strip().lower())
    if chapter_id is not None:
        q = q.filter(Question.chapter_id == int(chapter_id))
    return q


def get_generation_dashboard_status(db: Session) -> dict:
    """Return real-time database counts + live batch-job state (never leaks secrets!)."""
    state = _load_state()
    base = db.query(Question).filter(Question.generated_for_student_id.is_(None))
    total_q = base.count()
    off_cnt = base.filter(Question.verification_status.in_([LABEL_OFFICIAL, LABEL_CROSS_CHECKED, "Verified Official", "Official Answer Key", "Textbook Verified Answer"])).count()
    guide_cnt = base.filter(Question.verification_status.in_([LABEL_EDU_SOURCE, "Verified Educational Source"])).count()
    ai_cnt = base.filter(Question.verification_status.in_([LABEL_AI_ASSISTED, "AI-Assisted", "AI Generated Answer"])).count()
    pending_cnt = base.filter(Question.verification_status == LABEL_PENDING).count()
    unavail_cnt = base.filter(
        or_(
            Question.verification_status.in_([LABEL_UNVERIFIED, "Unverified"]),
            Question.correct_answer.is_(None),
            func.trim(Question.correct_answer) == "",
        )
    ).count()
    eligible_cnt = get_eligible_unanswered_query(db).count()

    with _LOCK:
        is_running = _RUNNING

    if state["status"] == "running" and not is_running:
        state["status"] = "paused"

    return {
        "running": is_running,
        "ai_quota": get_ai_quota_status(),
        "model": settings.GEMINI_MODEL if settings.AI_PROVIDER.lower() == "gemini" else settings.AI_MODEL,
        "provider": settings.AI_PROVIDER.lower(),
        "counts": {
            "total_questions": total_q,
            "total_unanswered": unavail_cnt,
            "eligible_unanswered": eligible_cnt,
            "ai_generated": ai_cnt,
            "existing_verified": off_cnt + guide_cnt,
            "officially_verified": off_cnt,
            "guide_verified": guide_cnt,
            "pending_review": pending_cnt,
            "generation_failures": len(state.get("failed_ids") or []),
            "remaining_unanswered": unavail_cnt,
        },
        "job": state,
    }


def _verify_secondary_connection() -> Optional[dict]:
    sec = get_secondary_provider_info()
    if not sec:
        return None
    url = f"{sec['base_url']}/chat/completions"
    headers = {"Authorization": f"Bearer {sec['api_key']}"} if sec["api_key"] else {}
    payload = {
        "model": sec["model"],
        "messages": [{"role": "user", "content": "Reply with OK"}],
        "max_tokens": 5,
    }
    try:
        r = httpx.post(url, headers=headers, json=payload, timeout=15.0)
        if r.status_code == 200:
            return {
                "ok": True,
                "provider": sec["provider"],
                "model": sec["model"],
                "status_code": 200,
                "message": f"Connected to secondary provider {sec['provider']} ({sec['model']}).",
            }
        return {
            "ok": False,
            "provider": sec["provider"],
            "model": sec["model"],
            "status_code": r.status_code,
            "message": f"Secondary provider {sec['provider']} returned HTTP {r.status_code}.",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": sec["provider"],
            "model": sec["model"],
            "status_code": 0,
            "message": f"Secondary provider error: {type(exc).__name__}",
        }


def verify_gemini_connection() -> dict:
    """Safe pre-flight check against configured primary (Gemini) or secondary provider (never exposes API keys!)."""
    if settings.AI_PROVIDER.lower() != "gemini":
        sec_res = _verify_secondary_connection()
        if sec_res and sec_res.get("ok"):
            return sec_res
        return {"ok": False, "provider": settings.AI_PROVIDER, "message": "AI_PROVIDER is not set to gemini and no healthy secondary provider is configured."}
    key = settings.GEMINI_API_KEY.strip()
    if not key:
        sec_res = _verify_secondary_connection()
        if sec_res and sec_res.get("ok"):
            return sec_res
        return {"ok": False, "provider": "gemini", "message": "GEMINI_API_KEY is missing in backend/.env."}
    if _is_gemini_in_cooldown():
        sec_res = _verify_secondary_connection()
        if sec_res and sec_res.get("ok"):
            return sec_res
        return {
            "ok": False,
            "provider": "gemini",
            "model": settings.GEMINI_MODEL,
            "status_code": 429,
            "message": "Gemini quota cooldown active (HTTP 429). Configure SECONDARY_AI_* or wait for quota reset.",
        }
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
    payload = {"contents": [{"parts": [{"text": "Reply with OK"}]}]}
    try:
        r = httpx.post(url, headers={"x-goog-api-key": key}, json=payload, timeout=15.0)
        if r.status_code == 200:
            return {
                "ok": True,
                "provider": "gemini",
                "model": settings.GEMINI_MODEL,
                "status_code": 200,
                "message": f"Connected to {settings.GEMINI_MODEL} successfully.",
            }
        if r.status_code == 429:
            _mark_gemini_quota_exhausted("HTTP 429 pre-flight check")
            sec_res = _verify_secondary_connection()
            if sec_res and sec_res.get("ok"):
                return sec_res
            return {
                "ok": False,
                "provider": "gemini",
                "model": settings.GEMINI_MODEL,
                "status_code": 429,
                "message": "Gemini API returned HTTP 429 (quota exhausted / rate limited). Wait for reset or enable billing.",
            }
        return {
            "ok": False,
            "provider": "gemini",
            "model": settings.GEMINI_MODEL,
            "status_code": r.status_code,
            "message": f"Gemini API returned HTTP {r.status_code}.",
        }
    except Exception as exc:
        return {
            "ok": False,
            "provider": "gemini",
            "model": settings.GEMINI_MODEL,
            "status_code": 0,
            "message": f"Connection error: {type(exc).__name__}",
        }


def _build_prompts(q: Question, rag_ctx: str, retry_reason: str = "") -> tuple[str, str]:
    subj_low = (q.subject or "").strip().lower()
    marks = int(q.marks or 1)
    subj_rule = _SUBJECT_GUIDANCE.get(subj_low, "Provide accurate, syllabus-relevant curriculum answers with clear logical points.")
    depth_rule = _MARKS_DEPTH_GUIDE.get(marks, f"{marks} marks: Match answer depth proportionally to {marks} mark(s).")
    is_tamil = (q.medium or "").lower() == "tamil" or subj_low == "tamil" or bool(re.search(r"[\u0B80-\u0BFF]{5,}", q.question_text or ""))

    lang_rule = (
        "LANGUAGE REQUIREMENT: Answer in clean, grammatically correct UTF-8 Tamil Unicode (never legacy Bamini/Vanavil fonts), "
        "keeping standard English technical acronyms, symbols, chemical formulas, and numbers accurately."
        if is_tamil
        else "LANGUAGE REQUIREMENT: Answer in clear, grammatically correct English."
    )
    type_rule = ""
    if q.question_type == "MCQ":
        type_rule = (
            "MCQ RULE: 'correct_answer' MUST be ONLY the single letter A, B, C, or D matching the best option in the question. "
            "Put the option text and brief logical reasoning in 'explanation'."
        )
    elif q.question_type == "true_false":
        type_rule = (
            "TRUE/FALSE RULE: Start 'correct_answer' with exactly 'True' or 'False', followed by '. ' and the corrected/supporting sentence if False."
        )
    elif q.question_type == "fill_blank":
        type_rule = "FILL-IN-THE-BLANK RULE: Put ONLY the exact missing word/phrase in 'correct_answer', and explain why in 'explanation'."

    retry_note = f"\nIMPORTANT RETRY FIX: Previous attempt was rejected because: {retry_reason}. Fix that completely!" if retry_reason else ""

    sys_prompt = (
        "You are a senior Tamil Nadu State Board (Samacheer Kalvi) subject-matter teacher and board-exam evaluator for Classes 10, 11, and 12.\n"
        "Answer ONLY the exact question provided. NEVER output placeholder text like 'Answer not available', generic filler, or unrelated textbook paragraphs.\n"
        f"{subj_rule}\n"
        f"{depth_rule}\n"
        f"{lang_rule}\n"
        f"{type_rule}\n"
        "Return STRICT JSON ONLY with keys:\n"
        '{"correct_answer": string, "explanation": string, "marking_scheme": string}'
        f"{retry_note}"
    )

    opts_str = ""
    if q.options:
        try:
            opts_dict = q.options if isinstance(q.options, dict) else json.loads(q.options)
            opts_str = "\nOptions:\n" + "\n".join(f"  {k}) {v}" for k, v in opts_dict.items())
        except Exception:
            opts_str = f"\nOptions: {q.options}"

    ctx_block = f"\nRelevant Textbook Excerpt (use only if directly relevant):\n{rag_ctx[:1400]}" if rag_ctx.strip() else ""
    user_prompt = (
        f"Board: {q.board}\n"
        f"Standard: {q.standard} | Medium: {q.medium} | Subject: {q.subject}\n"
        f"Chapter: Ch.{q.chapter_number or 1} — {q.chapter_name or 'General'} | Topic: {q.topic or 'General'}\n"
        f"Question Type: {q.question_type} | Actual Marks: {marks}\n"
        f"Question: {q.question_text}{opts_str}"
        f"{ctx_block}"
    )
    return sys_prompt, user_prompt


def validate_ai_generated_answer(q: Question, ans_text: str, explanation: str) -> tuple[bool, str, str]:
    """Validate correctness, relevance, language, and marks-based depth before saving to SQLite."""
    ans = (ans_text or "").strip()
    expl = (explanation or "").strip()
    if not ans:
        return False, "", "empty_answer"
    if _PLACEHOLDER_RE.search(ans):
        return False, "", "placeholder_or_refusal"

    # Existing core anti-mismatch validator
    ok, cleaned, reason = validate_answer_for_question(q, ans)
    if not ok:
        return False, "", reason

    # MCQ strict option check
    if q.question_type == "MCQ":
        ltr = cleaned.strip().upper()[:1]
        if ltr not in ("A", "B", "C", "D"):
            return False, "", f"invalid_mcq_letter:{cleaned[:20]}"
        opts = q.options if isinstance(q.options, dict) else None
        if isinstance(opts, dict) and opts and ltr not in opts:
            return False, "", f"mcq_letter_not_in_options:{ltr}"
        if len(expl) < 8:
            return False, "", "mcq_explanation_too_short"
        return True, ltr, "ok"

    # True/False check
    if q.question_type == "true_false":
        if not re.match(r"^(?:true|false)\b", cleaned, re.I):
            return False, "", "true_false_missing_bool_prefix"
        return True, cleaned, "ok"

    # Marks-based minimum depth check (for descriptive questions)
    if q.question_type != "fill_blank":
        marks = int(q.marks or 1)
        min_len = _MIN_DEPTH_BY_MARKS.get(marks, 20)
        if len(cleaned) < min_len:
            return False, "", f"too_short_for_{marks}_marks:{len(cleaned)}<{min_len}"

    # Language check for Tamil-medium or Tamil-subject answers (skip pure math/numeric answers)
    expects_tamil = (
        (q.subject or "").lower() == "tamil"
        or (q.medium or "").lower() == "tamil"
    )
    if expects_tamil and not q.is_math and q.question_type not in ("fill_blank",):
        alpha_chars = re.findall(r"[A-Za-z]", cleaned)
        tamil_chars = re.findall(r"[\u0B80-\u0BFF]", cleaned)
        if len(tamil_chars) < 5 and len(alpha_chars) > 25:
            return False, "", "expected_tamil_unicode_got_english"

    return True, cleaned, "ok"


def _call_secondary_sync(sys_prompt: str, user_prompt: str, max_retries: int = 2) -> tuple[Optional[dict], int, str, str]:
    """Call configured secondary OpenAI-compatible provider (openai, groq, openrouter, ollama)."""
    sec = get_secondary_provider_info()
    if not sec:
        return None, 0, "secondary_not_configured", ""
    url = f"{sec['base_url']}/chat/completions"
    headers = {"Authorization": f"Bearer {sec['api_key']}"} if sec["api_key"] else {}
    payload = {
        "model": sec["model"],
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    label = f"{sec['provider'].title()} AI-Generated Suggested Answer ({sec['model']})"
    backoff = 4.0
    for attempt in range(max_retries + 1):
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=45.0)
            if r.status_code == 200:
                data = r.json()
                raw_text = data["choices"][0]["message"]["content"]
                return json.loads(raw_text), 200, "", label
            if r.status_code == 429 and attempt < max_retries:
                time.sleep(backoff)
                backoff = min(32.0, backoff * 2)
                continue
            return None, r.status_code, f"{sec['provider']} HTTP {r.status_code}", label
        except json.JSONDecodeError:
            return None, 200, "invalid_json_response", label
        except Exception as exc:
            if attempt < 1:
                time.sleep(3.0)
                continue
            return None, 0, f"{type(exc).__name__}", label
    return None, 429, f"{sec['provider']} quota exhausted (HTTP 429)", label


def _call_provider_sync(sys_prompt: str, user_prompt: str, max_retries: int = 3) -> tuple[Optional[dict], int, str, str]:
    """Unified provider call: primary Gemini (respecting cooldown + backoff) with optional secondary fallback."""
    if settings.AI_PROVIDER.lower() == "gemini" and has_ai_credentials() and not _is_gemini_in_cooldown():
        parsed, code, err = _call_gemini_sync(sys_prompt, user_prompt, max_retries=max_retries)
        if code == 200 and parsed:
            return parsed, 200, "", f"Gemini AI-Generated Suggested Answer ({settings.GEMINI_MODEL})"
        if code == 429 and has_secondary_ai_configured():
            return _call_secondary_sync(sys_prompt, user_prompt)
        return parsed, code, err, f"Gemini AI-Generated Suggested Answer ({settings.GEMINI_MODEL})"
    if has_secondary_ai_configured():
        return _call_secondary_sync(sys_prompt, user_prompt)
    return None, 429 if _is_gemini_in_cooldown() else 0, "Gemini quota exhausted (HTTP 429)" if _is_gemini_in_cooldown() else "No AI provider configured", ""


def _call_gemini_sync(sys_prompt: str, user_prompt: str, max_retries: int = 3) -> tuple[Optional[dict], int, str]:
    """Call Gemini with exponential backoff on HTTP 429. Never logs or leaks API key!"""
    key = settings.GEMINI_API_KEY.strip()
    if not key:
        return None, 0, "GEMINI_API_KEY missing"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent"
    payload = {
        "contents": [{"role": "user", "parts": [{"text": f"{sys_prompt}\n\n{user_prompt}"}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    backoff = 8.0
    for attempt in range(max_retries + 1):
        try:
            r = httpx.post(url, headers={"x-goog-api-key": key}, json=payload, timeout=45.0)
            if r.status_code == 200:
                data = r.json()
                raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(raw_text), 200, ""
            if r.status_code == 429 or "RESOURCE_EXHAUSTED" in r.text:
                if attempt < max_retries:
                    time.sleep(backoff)
                    backoff = min(64.0, backoff * 2)
                    continue
                _mark_gemini_quota_exhausted("HTTP 429 during batch generation")
                return None, 429, "Gemini quota exhausted (HTTP 429)"
            return None, r.status_code, f"Gemini HTTP {r.status_code}"
        except json.JSONDecodeError:
            return None, 200, "invalid_json_response"
        except Exception as exc:
            if attempt < 2:
                time.sleep(4.0)
                continue
            return None, 0, f"{type(exc).__name__}"
    return None, 429, "Gemini quota exhausted after retries"


def generate_single_question_answer(db: Session, q: Question) -> tuple[bool, str, dict]:
    """Generate, validate, retry once on validation failure, and save immediately."""
    # Safety: never overwrite verified answers!
    if (q.verification_status or "") in _PROTECTED_STATUSES:
        return False, "protected_verified", {}

    is_pyq = (q.question_category or "") == "previous_year"
    chunks = retrieve_relevant_chunks(
        db=db,
        board=q.board,
        standard=q.standard,
        medium=q.medium,
        subject=q.subject,
        query=q.question_text,
        chapter_id=(None if is_pyq else q.chapter_id),
        top_k=4,
        allow_cross_chapter=True,
        allow_cross_standard_language_fallback=True,
    )
    rag_ctx = "\n".join(c.content for c in chunks)

    retry_reason = ""
    for attempt in range(2):
        sys_p, usr_p = _build_prompts(q, rag_ctx, retry_reason=retry_reason)
        parsed, status_code, err, source_label = _call_provider_sync(sys_p, usr_p)
        if status_code == 429:
            return False, "quota_429", {"error": err}
        if not parsed:
            retry_reason = err or "empty_model_response"
            continue
        ans_raw = str(parsed.get("correct_answer") or "").strip()
        expl = str(parsed.get("explanation") or "").strip()
        ms = str(parsed.get("marking_scheme") or "").strip()
        ok, cleaned, vreason = validate_ai_generated_answer(q, ans_raw, expl)
        if not ok:
            retry_reason = vreason
            continue
        upsert_question_answer(
            db=db,
            question=q,
            answer_text=cleaned,
            explanation=expl,
            marking_scheme=ms,
            answer_source_type="ai_assisted",
            answer_source_url=None,
            answer_source_label=source_label or f"AI-Generated Suggested Answer ({settings.GEMINI_MODEL})",
            verification_status=LABEL_AI_ASSISTED,
            extraction_confidence=0.82,
            match_method="ai_batch_validated_solver",
            is_approved=None,
            log_status="ok",
            log_details=f"Batch-generated via {source_label} (attempt {attempt + 1}, {q.marks}m, {q.subject}).",
            commit=True,
        )
        return True, ("retried_ok" if attempt > 0 else "ok"), {
            "question_id": q.id,
            "subject": q.subject,
            "standard": q.standard,
            "medium": q.medium,
            "marks": q.marks,
            "question_type": q.question_type,
            "answer_preview": cleaned[:120],
            "explanation_preview": expl[:120],
        }
    return False, f"validation_failed:{retry_reason}", {"error": retry_reason}


def run_batch_sync(
    limit: Optional[int] = 10,
    standard: str = "",
    medium: str = "",
    subject: str = "",
    chapter_id: Optional[int] = None,
    mode: str = "batch",
    delay_seconds: float = 4.0,
    question_ids: Optional[list[int]] = None,
) -> dict:
    """Synchronous runner (usable by CLI test scripts AND background thread!)."""
    global _RUNNING, _PAUSE_REQUESTED
    with _LOCK:
        if _RUNNING:
            return {"started": False, "message": "A batch generation job is already running."}
        _RUNNING = True
        _PAUSE_REQUESTED = False

    db = SessionLocal()
    try:
        state = _load_state()
        if mode == "retry_failed":
            target_ids = list(state.get("failed_ids") or [])
            state["failed_ids"] = []
        elif mode == "resume" and state.get("pending_ids"):
            target_ids = list(state["pending_ids"])
        elif question_ids:
            target_ids = list(question_ids)
        else:
            q = get_eligible_unanswered_query(db, standard=standard, medium=medium, subject=subject, chapter_id=chapter_id)
            q = q.order_by(Question.standard, Question.subject, Question.id)
            if limit and limit > 0:
                q = q.limit(int(limit))
            target_ids = [r[0] for r in q.with_entities(Question.id).all()]

        state.update({
            "status": "running",
            "mode": mode,
            "filters": {"standard": standard, "medium": medium, "subject": subject, "chapter_id": chapter_id},
            "target_limit": len(target_ids) if mode != "resume" else max(state.get("target_limit", 0), state.get("processed", 0) + len(target_ids)),
            "pending_ids": list(target_ids),
            "last_error": "",
            "finished_at": None,
        })
        if mode != "resume":
            state["processed"] = 0
            state["generated_ok"] = 0
            state["retried_ok"] = 0
            state["failed_count"] = 0
            state["skipped_count"] = 0
            state["recent_generated"] = []
            state["started_at"] = _now_iso()
        _save_state(state)

        for idx, qid in enumerate(list(target_ids)):
            if _PAUSE_REQUESTED:
                state["status"] = "paused"
                _save_state(state)
                break

            q_obj = db.get(Question, qid)
            if not q_obj or (q_obj.verification_status or "") in _PROTECTED_STATUSES:
                state["skipped_count"] += 1
                state["pending_ids"] = [x for x in state["pending_ids"] if x != qid]
                _save_state(state)
                continue

            state["current_question_id"] = qid
            state["current_label"] = f"Q#{qid} ({q_obj.standard} {q_obj.medium} {q_obj.subject}, {q_obj.marks}m)"
            _save_state(state)

            ok, status_tag, info = generate_single_question_answer(db, q_obj)
            state["processed"] += 1
            if ok:
                state["generated_ok"] += 1
                if status_tag == "retried_ok":
                    state["retried_ok"] += 1
                state["pending_ids"] = [x for x in state["pending_ids"] if x != qid]
                recent = state.get("recent_generated") or []
                recent.insert(0, info)
                state["recent_generated"] = recent[:20]
            elif status_tag == "quota_429":
                state["status"] = "quota_paused"
                state["last_error"] = "Paused safely on HTTP 429 (Gemini quota exhausted). All completed answers were saved; click Resume after quota resets."
                _save_state(state)
                break
            else:
                state["failed_count"] += 1
                state["last_error"] = f"Q#{qid}: {info.get('error', status_tag)}"
                if qid not in state["failed_ids"]:
                    state["failed_ids"].append(qid)
                state["pending_ids"] = [x for x in state["pending_ids"] if x != qid]

            _save_state(state)
            if idx < len(target_ids) - 1 and delay_seconds > 0 and not _PAUSE_REQUESTED:
                time.sleep(delay_seconds)
        else:
            state["status"] = "completed"
            state["current_question_id"] = None
            state["current_label"] = ""
            state["finished_at"] = _now_iso()
            _save_state(state)

        return state
    except Exception as exc:
        st = _load_state()
        st["status"] = "failed"
        st["last_error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
        _save_state(st)
        return st
    finally:
        db.close()
        with _LOCK:
            _RUNNING = False


def start_batch_background(**kwargs) -> dict:
    """Launch batch generation in a background daemon thread so Admin UI polls live progress."""
    global _WORKER_THREAD
    with _LOCK:
        if _RUNNING:
            return {"started": False, "message": "A batch generation job is already running."}
    conn = verify_gemini_connection()
    if not conn.get("ok"):
        return {"started": False, "message": conn.get("message"), "connection": conn}
    _WORKER_THREAD = threading.Thread(target=run_batch_sync, kwargs=kwargs, daemon=True)
    _WORKER_THREAD.start()
    return {"started": True, "message": "AI batch answer generation started.", "connection": conn}


def pause_batch() -> dict:
    global _PAUSE_REQUESTED
    _PAUSE_REQUESTED = True
    st = _load_state()
    if not _RUNNING:
        st["status"] = "paused"
        _save_state(st)
    return {"ok": True, "message": "Pause requested — current question will finish saving safely."}
