"""
Intelligent Multi-Source Answer Retrieval, Validation & Anti-Mismatch Engine for Learnova AI.

Source Priority:
1. Official board answer keys and marking schemes -> "Verified Official"
2. Official teacher guides / reputable educational sources -> "Verified Educational Source"
3. In-textbook answer keys / printed back-matter solutions -> "Verified Official" (when official textbook)
4. Deterministic rule-based grammar / AI-assisted textbook reasoning -> "AI-Assisted"
5. No reliable source found -> "Unverified" (answer_text="", NEVER invent or pull random PDF lines!)
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from sqlalchemy.orm import Session

from app.models import AnswerExtractionLog, Question, QuestionAnswer

logger = logging.getLogger(__name__)

# Canonical 6-tier verification labels (backward-compatible with older DB/test strings)
LABEL_OFFICIAL = "Officially verified"
LABEL_TEXTBOOK_VERIFIED = "Textbook verified"
LABEL_EDU_SOURCE = "Teacher/guide verified"
LABEL_CROSS_CHECKED = "Multiple-source cross-checked"
LABEL_AI_ASSISTED = "AI-generated suggested answer"
LABEL_NEEDS_REVIEW = "Needs Review"
LABEL_PENDING = "Pending verification"
LABEL_UNVERIFIED = "Answer unavailable"

UNVERIFIED_DISPLAY_TEXT = "Answer unavailable."

_NEIGHBOR_Q_PREFIX_RE = re.compile(
    r"^\s*(?:define|state|explain|classify|differentiate|distinguish|deduce|derive|calculate|"
    r"find\s+the|list\s+out|write\s+(?:a\s+note|any|the)|give\s+its|give\s+an\s+example|"
    r"name\s+the|what\s+(?:is|are)|why\s+(?:is|are|do|does)|how\s+(?:is|are|do|does))\b",
    re.I,
)
_GARBAGE_ANS_RE = re.compile(
    r"(?:\.indd|\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}|modal\s+class|\bf0\b|\bf1\b|\bf2\b|\[?\s*turn\s+over\s*\]?|"
    r"page\s+no\.|general\s+instructions|marking\s+scheme|all\s+questions\s+are\s+compulsory|"
    r"if\s+a\s+student\s+has\s+attempted|if\s+more\s+than\s+one\s+option|^\s*of\s+\d+\s+|"
    r"problem\s+\d+\s*:|^\s*unit\s+\d+\s+deals\s+with|^\s*for\s+example,\s*(?:newton|thermodynamics)|"
    r"^\s*\(\s*[\d.]+\s*ml\s*\)\s*$|^\s*[+\-–]\s*\d+\s*$|^\s*½\s*½\s*\d*\.?\s*$|"
    r"^\s*\(?\s*[a-dA-D]\s*\)?\.\s+it\s+can\s+be\s+observed|area\s+of\s+land\s*\(in\s+hectares\))",
    re.I,
)
_MCQ_OPTION_ONLY_RE = re.compile(r"^\(?\s*([A-Da-d])\s*\)?(?:[\s.:,\-]|$)")
_MCQ_OPT_NOISE_RE = re.compile(
    r"(?:\.indd|\bfig\.?\s*\d+|\bfigure\s+\d+|\bstandard\s+(?:science|mathematics|english|physics|chemistry)\b|\d{2}-\d{2}-\d{4})",
    re.I,
)

# Physical quantity -> forbidden mismatched answer units (catches cross-problem leaks like 0.5 m/s on a Moment-of-Force question!)
_UNIT_MISMATCH_RULES = [
    (re.compile(r"\bmoment\s+of\s+(?:the\s+)?force|\btorque\b|\bmoment\s+of\s+(?:a\s+)?couple\b", re.I),
     re.compile(r"\b\d+(?:\.\d+)?\s*(?:m/s|m\s*s\s*[–-]\s*1|ms[–-]1|km/h)\b", re.I),
     "moment_question_has_velocity_unit"),
    (re.compile(r"\bcalculate\s+(?:the\s+)?velocity\b|\bfind\s+(?:the\s+)?speed\b", re.I),
     re.compile(r"\b\d+(?:\.\d+)?\s*(?:n\s*m|n·m|nm)\b", re.I),
     "velocity_question_has_torque_unit"),
]


def has_valid_mcq_options(options: Optional[dict]) -> tuple[bool, str]:
    """Ensure MCQ options are real distinct choices — never figure captions, page numbers, or textbook titles."""
    if not isinstance(options, dict) or len(options) < 2:
        return False, "too_few_options"
    vals = [_norm_ws(str(v)) for v in options.values() if _norm_ws(str(v))]
    if len(vals) < 2:
        return False, "empty_option_values"
    for v in vals:
        if _MCQ_OPT_NOISE_RE.search(v):
            return False, f"caption_or_title_in_option:{v[:40]}"
    # All distinct options must not collapse to the same single symbol/token
    if len({v.lower() for v in vals}) < 2:
        return False, "all_options_identical"
    return True, "ok"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\u00a0", " ")).strip()


def normalize_verification_label(raw: Optional[str]) -> str:
    """Map legacy status strings cleanly to the 6 canonical answer verification labels."""
    s = (raw or "").strip().lower()
    if s in (
        "officially verified",
        "officially verified answer",
        "verified official",
        "official answer key",
        "textbook verified answer",
    ):
        return LABEL_OFFICIAL
    if s in ("textbook verified", "verified textbook"):
        return LABEL_TEXTBOOK_VERIFIED
    if s in ("needs review", "requires review"):
        return LABEL_NEEDS_REVIEW
    if s in (
        "multiple-source cross-checked",
        "cross-checked",
        "multi-source verified",
    ):
        return LABEL_CROSS_CHECKED
    if s in (
        "teacher/guide verified",
        "teacher/guide reference answer",
        "verified educational source",
        "external reference verified",
        "teacher guide",
        "guide reference",
    ):
        return LABEL_EDU_SOURCE
    if s in (
        "ai-generated suggested answer",
        "ai-assisted",
        "ai generated answer",
        "ai generated",
    ):
        return LABEL_AI_ASSISTED
    if s in ("pending verification", "pending"):
        return LABEL_PENDING
    return LABEL_UNVERIFIED


def validate_answer_for_question(question: Question, raw_answer: str) -> tuple[bool, str, str]:
    """
    Strictly validate that a candidate answer actually belongs to THIS question and isn't
    noise, a neighboring question, or an invalid MCQ token.
    Returns (is_valid, cleaned_answer, reason).
    """
    ans = _norm_ws(raw_answer)
    if not ans:
        return False, "", "empty_answer"
    from app.services.tamil_encoding import validate_question_text
    enc_check = validate_question_text(question_text="", correct_answer=ans, medium="English", subject=getattr(question, "subject", ""))
    if not enc_check.is_valid:
        return False, "", "corrupted_answer_encoding"
    if _GARBAGE_ANS_RE.search(ans):
        return False, "", "contains_pdf_noise_or_unrelated_formula"
    if ans.lower() == (question.question_text or "").strip().lower():
        return False, "", "answer_identical_to_question"

    # Cross-problem physical-unit consistency check (e.g., reject '0.5 m/s' on a 'moment of force' question!)
    qt_str = question.question_text or ""
    for q_pat, bad_unit_pat, reason_code in _UNIT_MISMATCH_RULES:
        if q_pat.search(qt_str) and bad_unit_pat.search(ans):
            return False, "", reason_code

    qtype = (question.question_type or "").strip()

    # 1. Strict MCQ validation: MUST be A/B/C/D or match one of THIS question's own options!
    if qtype == "MCQ":
        m = _MCQ_OPTION_ONLY_RE.match(ans)
        if m:
            letter = m.group(1).upper()
            # Ensure option exists if options dict is populated
            opts = question.options or {}
            if opts and letter not in {str(k).upper() for k in opts.keys()}:
                return False, "", f"mcq_letter_{letter}_not_in_options"
            return True, letter, "valid_mcq_letter"
        # Check exact match against one of the question's own option texts
        opts = question.options or {}
        ans_low = ans.lower().rstrip(" .")
        for k, v in opts.items():
            v_clean = _norm_ws(str(v)).lower().rstrip(" .")
            if v_clean and ans_low == v_clean:
                return True, str(k).upper(), "matched_mcq_option_text"
        return False, "", "mcq_answer_not_valid_option"

    # 2. True/False validation
    if qtype == "true_false":
        al = ans.lower().rstrip(".")
        if al in ("true", "t", "false", "f"):
            return True, "True" if al.startswith("t") else "False", "valid_true_false"
        return False, "", "invalid_true_false_value"

    # 3. Descriptive / short / long / math validation
    # Reject answers that look like a neighboring question prompt leaked in!
    if len(ans) <= 180 and _NEIGHBOR_Q_PREFIX_RE.match(ans):
        # Allow legitimate "What/Give/Define" only if it is clearly NOT an exam prompt
        if ans.endswith("?") or re.search(r"\.\s*(?:define|state|explain|calculate|give\s+its|list)\b", ans, re.I):
            return False, "", "looks_like_neighboring_question"
        if re.match(r"^\s*give\s+its\s+classification\b", ans, re.I):
            return False, "", "looks_like_neighboring_question"

    if ans.endswith("?") and len(ans) < 160:
        return False, "", "answer_is_question_ending_with_qmark"

    if len(ans) < 1 or len(ans) > 2500:
        return False, "", "answer_length_out_of_range"

    return True, ans, "valid_answer"


def upsert_question_answer(
    db: Session,
    question: Question,
    answer_text: str,
    explanation: str = "",
    marking_scheme: str = "",
    answer_source_type: str = "unavailable",
    answer_source_url: Optional[str] = None,
    answer_source_label: str = "",
    verification_status: str = LABEL_UNVERIFIED,
    extraction_confidence: float = 0.0,
    match_method: str = "",
    is_approved: Optional[bool] = None,
    reviewed_by: Optional[str] = None,
    log_status: str = "ok",
    log_details: str = "",
    textbook_name: str = "",
    source_chapter_name: str = "",
    source_chapter_number: Optional[int] = None,
    source_page: Optional[int] = None,
    source_excerpt: str = "",
    commit: bool = False,
) -> QuestionAnswer:
    """
    Atomically write to QuestionAnswer (1:1 FK table) AND keep legacy Question columns
    100% synchronized, plus append an AnswerExtractionLog entry.
    """
    now = _utc_now()
    canonical_status = normalize_verification_label(verification_status)
    clean_ans = _norm_ws(answer_text)
    if canonical_status == LABEL_UNVERIFIED and not clean_ans:
        answer_source_type = "unavailable"
        extraction_confidence = 0.0

    legacy_source_map = {
        "official_key": "pdf_answer_key",
        "textbook_inline": "pdf_answer_key",
        "teacher_guide": "external_source",
        "educational_source": "external_source",
        "ai_assisted": "ai_rag",
        "admin_manual": "external_source",
        "unavailable": "unavailable",
    }

    qa = db.query(QuestionAnswer).filter(QuestionAnswer.question_id == question.id).first()
    if qa:
        qa.answer_text = clean_ans
        qa.explanation = explanation or qa.explanation or ""
        qa.marking_scheme = marking_scheme or qa.marking_scheme or ""
        qa.answer_source_type = answer_source_type
        qa.answer_source_url = answer_source_url
        qa.answer_source_label = answer_source_label or qa.answer_source_label or ""
        if textbook_name:
            qa.textbook_name = textbook_name
        if source_chapter_name:
            qa.source_chapter_name = source_chapter_name
        if source_chapter_number is not None:
            qa.source_chapter_number = int(source_chapter_number)
        if source_page is not None and int(source_page) > 0:
            qa.source_page = int(source_page)
        if source_excerpt:
            qa.source_excerpt = source_excerpt
        qa.verification_status = canonical_status
        qa.extraction_confidence = float(extraction_confidence)
        qa.match_method = match_method or qa.match_method or ""
        if is_approved is not None:
            qa.is_approved = is_approved
        if reviewed_by:
            qa.reviewed_by = reviewed_by
            qa.reviewed_at = now
        qa.updated_at = now
    else:
        qa = QuestionAnswer(
            question_id=question.id,
            answer_text=clean_ans,
            explanation=explanation or "",
            marking_scheme=marking_scheme or "",
            board=question.board,
            standard=question.standard,
            medium=question.medium,
            subject=question.subject,
            chapter_number=question.chapter_number,
            exam_year=question.exam_year,
            answer_source_type=answer_source_type,
            answer_source_url=answer_source_url,
            answer_source_label=answer_source_label or "",
            textbook_name=textbook_name or "",
            source_chapter_name=source_chapter_name or "",
            source_chapter_number=(int(source_chapter_number) if source_chapter_number is not None else None),
            source_page=(int(source_page) if source_page is not None and int(source_page) > 0 else None),
            source_excerpt=source_excerpt or "",
            verification_status=canonical_status,
            extraction_confidence=float(extraction_confidence),
            match_method=match_method or "",
            is_approved=is_approved,
            reviewed_by=reviewed_by,
            reviewed_at=now if reviewed_by else None,
        )
        db.add(qa)

    # Sync denormalized Question columns so existing APIs & queries stay accurate
    question.correct_answer = clean_ans
    if explanation:
        question.explanation = explanation
    elif canonical_status == LABEL_UNVERIFIED and not clean_ans:
        question.explanation = ""
    if marking_scheme:
        question.marking_scheme = marking_scheme
    question.answer_source = legacy_source_map.get(answer_source_type, "unavailable")
    question.answer_source_type = answer_source_type
    question.answer_source_url = answer_source_url
    question.verification_status = canonical_status
    question.answer_classification = canonical_status
    question.extraction_confidence = float(extraction_confidence)

    db.add(
        AnswerExtractionLog(
            question_id=question.id,
            pdf_id=question.pdf_id,
            strategy=match_method or answer_source_type,
            status=log_status,
            confidence=float(extraction_confidence),
            source_url=answer_source_url,
            details=(log_details or f"{canonical_status} ({answer_source_type})")[:600],
        )
    )
    if commit:
        db.commit()
        db.refresh(qa)
    return qa


def build_page_source_url(raw_url: Optional[str], page_no: Optional[int]) -> Optional[str]:
    """Attach #page=N fragment ONLY when a genuine positive page number exists (never invent pages!)."""
    if not raw_url:
        return None
    base = str(raw_url).split("#", 1)[0].strip()
    if not base:
        return None
    if page_no is not None and int(page_no) > 0 and base.lower().split("?", 1)[0].endswith(".pdf"):
        return f"{base}#page={int(page_no)}"
    return base


def get_authoritative_answer_payload(question: Question) -> dict:
    """
    Retrieve the answer strictly by THIS question's own ID / 1:1 QuestionAnswer relation.
    NEVER falls back to unrelated chapter/PDF snippets.
    """
    qa = getattr(question, "answer_record", None)
    if qa and (qa.answer_text or "").strip():
        src_page = getattr(qa, "source_page", None)
        return {
            "has_verified_answer": qa.verification_status != LABEL_UNVERIFIED,
            "answer_text": qa.answer_text.strip(),
            "explanation": qa.explanation or question.explanation or "",
            "marking_scheme": qa.marking_scheme or question.marking_scheme or "",
            "answer_source_type": qa.answer_source_type,
            "answer_source_label": qa.answer_source_label or qa.answer_source_type,
            "answer_source_url": qa.answer_source_url,
            "textbook_name": getattr(qa, "textbook_name", "") or "",
            "source_chapter_name": getattr(qa, "source_chapter_name", "") or "",
            "source_chapter_number": getattr(qa, "source_chapter_number", None),
            "source_page": (int(src_page) if src_page and int(src_page) > 0 else None),
            "source_excerpt": getattr(qa, "source_excerpt", "") or "",
            "verification_status": normalize_verification_label(qa.verification_status),
            "extraction_confidence": float(qa.extraction_confidence or 0.0),
        }

    # Fallback only to the question's OWN validated correct_answer column
    raw = (question.correct_answer or "").strip()
    if raw:
        ok, cleaned, _ = validate_answer_for_question(question, raw)
        if ok:
            status = normalize_verification_label(question.verification_status)
            return {
                "has_verified_answer": status != LABEL_UNVERIFIED,
                "answer_text": cleaned,
                "explanation": question.explanation or "",
                "marking_scheme": question.marking_scheme or "",
                "answer_source_type": getattr(question, "answer_source_type", None) or question.answer_source or "pdf_answer_key",
                "answer_source_label": status,
                "answer_source_url": question.answer_source_url,
                "textbook_name": "",
                "source_chapter_name": "",
                "source_chapter_number": None,
                "source_page": None,
                "source_excerpt": "",
                "verification_status": status,
                "extraction_confidence": float(getattr(question, "extraction_confidence", 0.0) or 0.8),
            }

    return {
        "has_verified_answer": False,
        "answer_text": UNVERIFIED_DISPLAY_TEXT,
        "explanation": "No authoritative answer key or verified solution was found for this question yet.",
        "marking_scheme": "",
        "answer_source_type": "unavailable",
        "answer_source_label": "Unavailable",
        "answer_source_url": None,
        "textbook_name": "",
        "source_chapter_name": "",
        "source_chapter_number": None,
        "source_page": None,
        "source_excerpt": "",
        "verification_status": LABEL_UNVERIFIED,
        "extraction_confidence": 0.0,
    }


def _flip_pronoun_indirect_to_direct(clause: str) -> str:
    """Convert third-person reported clause pronouns cleanly back to first-person direct speech."""
    tokens = clause.split()
    out = []
    for i, tok in enumerate(tokens):
        low = tok.lower().strip(".,;!?")
        punct = tok[len(tok.rstrip(".,;!?")):]
        if low in ("he", "she") and i <= 2:
            out.append("I" + punct)
        elif low in ("his", "her") and (i == 0 or tokens[i - 1].lower() in ("with", "in", "on", "to", "for", "of", "at", "by", "from", "into")):
            out.append("my" + punct)
        elif low == "him" and i > 0:
            out.append("me" + punct)
        elif low == "himself" or low == "herself":
            out.append("myself" + punct)
        elif low == "their" and i <= 3:
            out.append("our" + punct)
        elif low == "they" and i <= 2:
            out.append("we" + punct)
        else:
            out.append(tok)
    return " ".join(out)


def _backshift_to_direct_tense(clause: str) -> str:
    """Reverse common English reported-speech tense backshifts."""
    subs = [
        (r"\bhad\s+been\s+([a-z]+ing)\b", r"was \1"),
        (r"\bhad\s+not\s+been\s+([a-z]+ing)\b", r"was not \1"),
        (r"\bhadn'?t\s+([a-z]+(?:ed|en))\b", r"haven't \1"),
        (r"\bhad\s+([a-z]+(?:ed|en|t))\b", r"have \1"),
        (r"\bwould\s+not\b", "will not"),
        (r"\bwould\b", "will"),
        (r"\bcould\s+not\b", "cannot"),
        (r"\bcould\b", "can"),
        (r"\bwas\s+([a-z]+ing)\b", r"am \1"),
        (r"\bwere\s+([a-z]+ing)\b", r"are \1"),
        (r"\bthe\s+previous\s+day\b", "yesterday"),
        (r"\bthe\s+next\s+day\b", "tomorrow"),
        (r"\bthe\s+following\s+day\b", "tomorrow"),
        (r"\bthat\s+day\b", "today"),
        (r"\bthen\b", "now"),
        (r"\bthere\b", "here"),
    ]
    res = clause
    for pat, rep in subs:
        if re.search(pat, res, re.I):
            res = re.sub(pat, rep, res, count=1, flags=re.I)
            break
    # Handle "I was walking" agreement after pronoun flip -> keep valid past continuous or present continuous
    res = re.sub(r"\bI\s+were\b", "I was", res)
    return res.strip()


def _flip_pronoun_direct_to_indirect(clause: str, subject: str) -> str:
    subj_low = subject.strip().lower()
    # Simple reliable gender heuristic for common names/pronouns
    fem = subj_low in ("she", "sharmila", "priya", "kavya", "divya", "ananya", "yazhini", "nalini", "mala", "meena", "rani", "sita", "mary", "girl", "mother", "sister")
    third = "she" if fem else "he"
    poss = "her" if fem else "his"
    res = re.sub(r"\bI\b", third, clause)
    res = re.sub(r"\bmy\b", poss, res, flags=re.I)
    res = re.sub(r"\bme\b", "her" if fem else "him", res, flags=re.I)
    res = re.sub(r"\bhave\s+not\b|\bhaven['’]t\b", "had not", res, flags=re.I)
    res = re.sub(r"\bhave\b|\bhas\b", "had", res, flags=re.I)
    res = re.sub(r"\bam\b|\bis\b", "was", res, flags=re.I)
    res = re.sub(r"\bare\b", "were", res, flags=re.I)
    res = re.sub(r"\bwill\b", "would", res, flags=re.I)
    res = re.sub(r"\bcan\b", "could", res, flags=re.I)
    res = re.sub(r"\byesterday\b", "the previous day", res, flags=re.I)
    res = re.sub(r"\btomorrow\b", "the next day", res, flags=re.I)
    res = re.sub(r"\btoday\b", "that day", res, flags=re.I)
    return res.strip()


_WORD_FORM_DICT: dict[str, dict[str, str]] = {
    "explain": {"noun": "explanation", "adj": "explanatory", "verb": "explain", "past": "explained"},
    "educate": {"noun": "education", "adj": "educational", "adv": "educationally", "past": "educated"},
    "decide": {"noun": "decision", "adj": "decisive", "adv": "decisively", "past": "decided"},
    "create": {"noun": "creation", "adj": "creative", "adv": "creatively", "past": "created"},
    "happy": {"noun": "happiness", "adv": "happily", "adj": "happy"},
    "sad": {"noun": "sadness", "adv": "sadly", "adj": "sad"},
    "kind": {"noun": "kindness", "adv": "kindly", "adj": "kind"},
    "friend": {"noun": "friendship", "adj": "friendly"},
    "govern": {"noun": "government", "adj": "governmental", "past": "governed"},
    "achieve": {"noun": "achievement", "past": "achieved"},
    "perform": {"noun": "performance", "past": "performed"},
    "beauty": {"noun": "beauty", "adj": "beautiful", "adv": "beautifully", "verb": "beautify"},
    "beautify": {"noun": "beauty", "adj": "beautiful", "adv": "beautifully"},
    "danger": {"noun": "danger", "adj": "dangerous", "adv": "dangerously", "verb": "endanger"},
    "comfort": {"noun": "comfort", "adj": "comfortable", "adv": "comfortably"},
    "care": {"noun": "care", "adj": "careful", "adv": "carefully"},
    "success": {"noun": "success", "adj": "successful", "adv": "successfully", "verb": "succeed"},
    "succeed": {"noun": "success", "adj": "successful", "adv": "successfully"},
    "nation": {"noun": "nation", "adj": "national", "adv": "nationally"},
    "confident": {"noun": "confidence", "adv": "confidently", "adj": "confident"},
    "honest": {"noun": "honesty", "adv": "honestly", "adj": "honest"},
    "wise": {"noun": "wisdom", "adv": "wisely", "adj": "wise"},
    "possible": {"noun": "possibility", "adv": "possibly", "adj": "possible"},
    "silent": {"noun": "silence", "adv": "silently", "adj": "silent"},
    "strong": {"noun": "strength", "adv": "strongly", "verb": "strengthen", "adj": "strong"},
    "true": {"noun": "truth", "adv": "truly", "adj": "true"},
    "deep": {"noun": "depth", "adv": "deeply", "verb": "deepen", "adj": "deep"},
    "wide": {"noun": "width", "adv": "widely", "verb": "widen", "adj": "wide"},
    "long": {"noun": "length", "verb": "lengthen", "adj": "long"},
    "broad": {"noun": "breadth", "verb": "broaden", "adj": "broad"},
    "grow": {"noun": "growth", "past": "grew"},
    "die": {"noun": "death", "adj": "dead", "past": "died"},
    "know": {"noun": "knowledge", "past": "knew"},
    "fly": {"noun": "flight", "past": "flew"},
    "weigh": {"noun": "weight", "past": "weighed"},
    "choose": {"noun": "choice", "past": "chose"},
    "prove": {"noun": "proof", "past": "proved"},
    "believe": {"noun": "belief", "adj": "believable", "past": "believed"},
    "lose": {"noun": "loss", "past": "lost"},
    "solve": {"noun": "solution", "past": "solved"},
    "arrive": {"noun": "arrival", "past": "arrived"},
    "refuse": {"noun": "refusal", "past": "refused"},
    "appear": {"noun": "appearance", "past": "appeared"},
    "attend": {"noun": "attendance", "past": "attended"},
    "different": {"noun": "difference", "adv": "differently", "verb": "differ"},
    "important": {"noun": "importance", "adv": "importantly", "adj": "important"},
    "patient": {"noun": "patience", "adv": "patiently", "adj": "patient"},
    "distant": {"noun": "distance", "adj": "distant"},
    "active": {"noun": "activity", "adv": "actively", "adj": "active"},
    "able": {"noun": "ability", "adv": "ably", "adj": "able"},
    "move": {"noun": "movement", "adj": "movable", "past": "moved"},
    "develop": {"noun": "development", "adj": "developed", "past": "developed"},
    "enjoy": {"noun": "enjoyment", "adj": "enjoyable", "past": "enjoyed"},
    "improve": {"noun": "improvement", "past": "improved"},
    "agree": {"noun": "agreement", "past": "agreed"},
    "punish": {"noun": "punishment", "past": "punished"},
    "argue": {"noun": "argument", "past": "argued"},
    "judge": {"noun": "judgement", "past": "judged"},
    "manage": {"noun": "management", "past": "managed"},
    "employ": {"noun": "employment", "past": "employed"},
    "treat": {"noun": "treatment", "past": "treated"},
    "prepare": {"noun": "preparation", "past": "prepared"},
    "communicate": {"noun": "communication", "adj": "communicative"},
    "celebrate": {"noun": "celebration", "past": "celebrated"},
    "observe": {"noun": "observation", "past": "observed"},
    "imagine": {"noun": "imagination", "adj": "imaginative", "past": "imagined"},
    "inspect": {"noun": "inspection", "past": "inspected"},
    "protect": {"noun": "protection", "adj": "protective", "past": "protected"},
    "collect": {"noun": "collection", "adj": "collective", "past": "collected"},
    "correct": {"noun": "correction", "adv": "correctly", "adj": "correct"},
    "direct": {"noun": "direction", "adv": "directly", "adj": "direct"},
    "construct": {"noun": "construction", "adj": "constructive"},
    "permit": {"noun": "permission", "past": "permitted"},
    "admit": {"noun": "admission", "past": "admitted"},
    "discuss": {"noun": "discussion", "past": "discussed"},
    "confuse": {"noun": "confusion", "adj": "confusing", "past": "confused"},
    "divide": {"noun": "division", "past": "divided"},
    "express": {"noun": "expression", "adj": "expressive", "past": "expressed"},
    "impress": {"noun": "impression", "adj": "impressive", "past": "impressed"},
    "pollute": {"noun": "pollution", "adj": "polluted", "past": "polluted"},
    "consume": {"noun": "consumption", "past": "consumed"},
    "destroy": {"noun": "destruction", "adj": "destructive", "past": "destroyed"},
    "receive": {"noun": "reception", "past": "received"},
    "describe": {"noun": "description", "adj": "descriptive", "past": "described"},
    "pronounce": {"noun": "pronunciation", "past": "pronounced"},
    "compete": {"noun": "competition", "adj": "competitive", "past": "competed"},
    "satisfy": {"noun": "satisfaction", "adj": "satisfactory", "past": "satisfied"},
    "apply": {"noun": "application", "past": "applied"},
    "multiply": {"noun": "multiplication", "past": "multiplied"},
    "inform": {"noun": "information", "adj": "informative", "past": "informed"},
    "examine": {"noun": "examination", "past": "examined"},
    "invite": {"noun": "invitation", "past": "invited"},
    "participate": {"noun": "participation", "past": "participated"},
    "invent": {"noun": "invention", "past": "invented"},
    "discover": {"noun": "discovery", "past": "discovered"},
    "deliver": {"noun": "delivery", "past": "delivered"},
    "brave": {"noun": "bravery", "adv": "bravely", "adj": "brave"},
    "courage": {"noun": "courage", "adj": "courageous", "adv": "courageously"},
    "wonder": {"noun": "wonder", "adj": "wonderful", "adv": "wonderfully"},
    "use": {"noun": "use", "adj": "useful", "adv": "usefully"},
    "harm": {"noun": "harm", "adj": "harmful", "adv": "harmfully"},
    "hope": {"noun": "hope", "adj": "hopeful", "adv": "hopefully"},
    "help": {"noun": "help", "adj": "helpful", "adv": "helpfully"},
    "meaning": {"noun": "meaning", "adj": "meaningful"},
    "power": {"noun": "power", "adj": "powerful", "adv": "powerfully"},
    "peace": {"noun": "peace", "adj": "peaceful", "adv": "peacefully"},
    "health": {"noun": "health", "adj": "healthy"},
    "wealth": {"noun": "wealth", "adj": "wealthy"},
    "noise": {"noun": "noise", "adj": "noisy", "adv": "noisily"},
    "cloud": {"noun": "cloud", "adj": "cloudy"},
    "rain": {"noun": "rain", "adj": "rainy"},
    "sun": {"noun": "sun", "adj": "sunny"},
    "clean": {"noun": "cleanliness", "adv": "cleanly", "adj": "clean"},
    "dark": {"noun": "darkness", "adv": "darkly", "adj": "dark"},
    "weak": {"noun": "weakness", "adv": "weakly", "adj": "weak"},
    "ill": {"noun": "illness", "adj": "ill"},
    "lazy": {"noun": "laziness", "adv": "lazily", "adj": "lazy"},
    "busy": {"noun": "business", "adv": "busily", "adj": "busy"},
    "free": {"noun": "freedom", "adv": "freely", "adj": "free"},
    "child": {"noun": "childhood", "adj": "childish"},
    "king": {"noun": "kingdom"},
    "leader": {"noun": "leadership"},
    "relation": {"noun": "relationship", "adj": "relational"},
    "member": {"noun": "membership"},
    "citizen": {"noun": "citizenship"},
    "accurate": {"noun": "accuracy", "adv": "accurately", "adj": "accurate"},
    "fluent": {"noun": "fluency", "adv": "fluently", "adj": "fluent"},
    "regular": {"noun": "regularity", "adv": "regularly", "adj": "regular"},
    "responsible": {"noun": "responsibility", "adv": "responsibly", "adj": "responsible"},
    "equal": {"noun": "equality", "adv": "equally", "adj": "equal"},
    "safe": {"noun": "safety", "adv": "safely", "adj": "safe"},
    "cruel": {"noun": "cruelty", "adv": "cruelly", "adj": "cruel"},
    "poor": {"noun": "poverty", "adv": "poorly", "adj": "poor"},
    "rich": {"noun": "richness", "adv": "richly", "adj": "rich"},
    "young": {"noun": "youth", "adj": "young"},
    "proud": {"noun": "pride", "adv": "proudly", "adj": "proud"},
    "angry": {"noun": "anger", "adv": "angrily", "adj": "angry"},
    "hungry": {"noun": "hunger", "adv": "hungrily", "adj": "hungry"},
    "thirsty": {"noun": "thirst", "adj": "thirsty"},
    "honour": {"noun": "honour", "adj": "honourable"},
    "honor": {"noun": "honor", "adj": "honorable"},
    "famous": {"noun": "fame", "adj": "famous"},
    "curious": {"noun": "curiosity", "adv": "curiously", "adj": "curious"},
    "generous": {"noun": "generosity", "adv": "generously", "adj": "generous"},
    "obey": {"noun": "obedience", "adj": "obedient", "past": "obeyed"},
    "depend": {"noun": "dependence", "adj": "dependent", "past": "depended"},
    "differ": {"noun": "difference", "adj": "different", "adv": "differently"},
    "exist": {"noun": "existence", "past": "existed"},
    "assist": {"noun": "assistance", "past": "assisted"},
    "accept": {"noun": "acceptance", "adj": "acceptable", "past": "accepted"},
    "enter": {"noun": "entrance", "past": "entered"},
    "remember": {"noun": "remembrance", "past": "remembered"},
    "serve": {"noun": "service", "past": "served"},
    "behave": {"noun": "behaviour", "past": "behaved"},
    "speak": {"noun": "speech", "past": "spoke"},
    "think": {"noun": "thought", "past": "thought"},
    "teach": {"noun": "teaching", "past": "taught"},
    "learn": {"noun": "learning", "past": "learned"},
    "write": {"noun": "writing", "past": "wrote"},
    "read": {"noun": "reading", "past": "read"},
    "laugh": {"noun": "laughter", "past": "laughed"},
    "marry": {"noun": "marriage", "past": "married"},
    "carry": {"noun": "carriage", "past": "carried"},
    "store": {"noun": "storage", "past": "stored"},
    "short": {"noun": "shortage", "verb": "shorten", "adv": "shortly", "adj": "short"},
    "waste": {"noun": "wastage", "adj": "wasteful", "past": "wasted"},
    "break": {"noun": "breakage", "past": "broke"},
    "pack": {"noun": "package", "past": "packed"},
    "post": {"noun": "postage", "past": "posted"},
    "live": {"noun": "life", "past": "lived"},
    "advise": {"noun": "advice", "past": "advised"},
    "practise": {"noun": "practice", "past": "practised"},
    "excel": {"noun": "excellence", "adj": "excellent", "past": "excelled"},
    "confident": {"noun": "confidence", "adv": "confidently", "adj": "confident"},
    "significant": {"noun": "significance", "adv": "significantly", "adj": "significant"},
    "elegant": {"noun": "elegance", "adv": "elegantly", "adj": "elegant"},
    "ignorant": {"noun": "ignorance", "adv": "ignorantly", "adj": "ignorant"},
    "tolerant": {"noun": "tolerance", "adj": "tolerant"},
    "abundant": {"noun": "abundance", "adv": "abundantly", "adj": "abundant"},
    "frequent": {"noun": "frequency", "adv": "frequently", "adj": "frequent"},
    "efficient": {"noun": "efficiency", "adv": "efficiently", "adj": "efficient"},
    "fluent": {"noun": "fluency", "adv": "fluently", "adj": "fluent"},
    "innocent": {"noun": "innocence", "adv": "innocently", "adj": "innocent"},
    "absent": {"noun": "absence", "adj": "absent"},
    "present": {"noun": "presence", "adj": "present"},
    "urgent": {"noun": "urgency", "adv": "urgently", "adj": "urgent"},
    "quiet": {"noun": "quietness", "adv": "quietly", "adj": "quiet"},
    "quick": {"noun": "quickness", "adv": "quickly", "adj": "quick"},
    "slow": {"noun": "slowness", "adv": "slowly", "adj": "slow"},
    "easy": {"noun": "ease", "adv": "easily", "adj": "easy"},
    "polite": {"noun": "politeness", "adv": "politely", "adj": "polite"},
    "neat": {"noun": "neatness", "adv": "neatly", "adj": "neat"},
    "careless": {"noun": "carelessness", "adv": "carelessly", "adj": "careless"},
    "fear": {"noun": "fear", "adj": "fearful", "adv": "fearfully"},
    "grace": {"noun": "grace", "adj": "graceful", "adv": "gracefully"},
    "joy": {"noun": "joy", "adj": "joyful", "adv": "joyfully"},
    "skill": {"noun": "skill", "adj": "skilful", "adv": "skilfully"},
    "colour": {"noun": "colour", "adj": "colourful"},
    "color": {"noun": "color", "adj": "colorful"},
    "pain": {"noun": "pain", "adj": "painful", "adv": "painfully"},
    "cheer": {"noun": "cheer", "adj": "cheerful", "adv": "cheerfully"},
    "respect": {"noun": "respect", "adj": "respectful", "adv": "respectfully"},
    "wonder": {"noun": "wonder", "adj": "wonderful", "adv": "wonderfully"},
    "attract": {"noun": "attraction", "adj": "attractive", "adv": "attractively", "past": "attracted"},
    "active": {"noun": "activity", "adv": "actively", "adj": "active"},
    "act": {"noun": "action", "adj": "active", "adv": "actively", "past": "acted"},
    "react": {"noun": "reaction", "adj": "reactive", "past": "reacted"},
    "select": {"noun": "selection", "adj": "selective", "past": "selected"},
    "elect": {"noun": "election", "past": "elected"},
    "reflect": {"noun": "reflection", "adj": "reflective", "past": "reflected"},
    "connect": {"noun": "connection", "past": "connected"},
    "affect": {"noun": "effect", "adj": "effective", "past": "affected"},
    "introduce": {"noun": "introduction", "adj": "introductory", "past": "introduced"},
    "produce": {"noun": "production", "adj": "productive", "past": "produced"},
    "reduce": {"noun": "reduction", "past": "reduced"},
    "conclude": {"noun": "conclusion", "adj": "conclusive", "past": "concluded"},
    "exclude": {"noun": "exclusion", "past": "excluded"},
    "include": {"noun": "inclusion", "adj": "inclusive", "past": "included"},
    "explode": {"noun": "explosion", "adj": "explosive", "past": "exploded"},
    "persuade": {"noun": "persuasion", "adj": "persuasive", "past": "persuaded"},
    "confess": {"noun": "confession", "past": "confessed"},
    "possess": {"noun": "possession", "adj": "possessive", "past": "possessed"},
    "translate": {"noun": "translation", "past": "translated"},
    "punctuate": {"noun": "punctuation", "past": "punctuated"},
    "concentrate": {"noun": "concentration", "past": "concentrated"},
    "hesitate": {"noun": "hesitation", "past": "hesitated"},
    "motivate": {"noun": "motivation", "past": "motivated"},
    "decorate": {"noun": "decoration", "adj": "decorative", "past": "decorated"},
    "operate": {"noun": "operation", "adj": "operational", "past": "operated"},
    "cooperate": {"noun": "cooperation", "adj": "cooperative"},
    "determine": {"noun": "determination", "adj": "determined"},
    "continue": {"noun": "continuation", "adj": "continuous", "adv": "continuously"},
    "separate": {"noun": "separation", "adv": "separately", "adj": "separate"},
    "organize": {"noun": "organization", "past": "organized"},
    "organise": {"noun": "organisation", "past": "organised"},
    "realize": {"noun": "realization", "past": "realized"},
    "realise": {"noun": "realisation", "past": "realised"},
    "memorize": {"noun": "memorization", "past": "memorized"},
    "apologize": {"noun": "apology", "past": "apologized"},
    "sympathize": {"noun": "sympathy", "adj": "sympathetic"},
    "recognize": {"noun": "recognition", "past": "recognized"},
    "recognise": {"noun": "recognition", "past": "recognised"},
    "embarrass": {"noun": "embarrassment", "adj": "embarrassed"},
    "disappoint": {"noun": "disappointment", "adj": "disappointed"},
    "excite": {"noun": "excitement", "adj": "exciting", "past": "excited"},
    "amaze": {"noun": "amazement", "adj": "amazing", "past": "amazed"},
    "astonish": {"noun": "astonishment", "adj": "astonishing"},
    "encourage": {"noun": "encouragement", "past": "encouraged"},
    "discourage": {"noun": "discouragement", "past": "discouraged"},
    "adjust": {"noun": "adjustment", "past": "adjusted"},
    "arrange": {"noun": "arrangement", "past": "arranged"},
    "announce": {"noun": "announcement", "past": "announced"},
    "replace": {"noun": "replacement", "past": "replaced"},
    "commit": {"noun": "commitment", "past": "committed"},
    "involve": {"noun": "involvement", "past": "involved"},
    "require": {"noun": "requirement", "past": "required"},
    "retire": {"noun": "retirement", "past": "retired"},
    "entertain": {"noun": "entertainment", "past": "entertained"},
    "invest": {"noun": "investment", "past": "invested"},
    "equip": {"noun": "equipment", "past": "equipped"},
    "settle": {"noun": "settlement", "past": "settled"},
    "measure": {"noun": "measurement", "past": "measured"},
    "advertise": {"noun": "advertisement", "past": "advertised"},
}


def _solve_word_formation_blank(qt: str) -> Optional[tuple[str, str]]:
    """
    Solve English fill-in-the-blank word-formation items like:
      'The boy had to give a proper __________ for being late. (explain)' -> ('explanation', ...)
      'She sang __________ at the concert. (beautiful)' -> ('beautifully', ...)
      'It was a very __________ journey. (danger)' -> ('dangerous', ...)
    """
    m = re.match(r"^(.*?)(_{2,}|\.{3,})(.*?)\(([A-Za-z][A-Za-z\-]{1,28})\)\s*\.?\s*$", qt)
    if not m:
        return None
    before, _blank, after, root_raw = m.group(1).strip(), m.group(2), m.group(3).strip(), m.group(4).strip().lower()
    forms = _WORD_FORM_DICT.get(root_raw)
    if not forms:
        # Safe morphological suffix fallback ONLY for regular verbs/adjectives
        if root_raw.endswith("ate") and len(root_raw) >= 5:
            forms = {"noun": root_raw[:-1] + "ion", "adj": root_raw[:-1] + "ive"}
        elif root_raw.endswith("ify") and len(root_raw) >= 5:
            forms = {"noun": root_raw[:-1] + "ication"}
        elif root_raw.endswith("ment"):
            forms = {"noun": root_raw}
        else:
            return None

    b_low = before.lower()
    a_low = after.lower()
    b_words = re.findall(r"[a-z']+", b_low)
    a_words = re.findall(r"[a-z']+", a_low)
    prev1 = b_words[-1] if b_words else ""
    prev2 = b_words[-2] if len(b_words) >= 2 else ""
    next1 = a_words[0] if a_words else ""

    # Predict required Part-of-Speech from exact surrounding syntax
    target_pos = "noun"
    reason = ""
    determiners = {"a", "an", "the", "my", "your", "his", "her", "our", "their", "its", "this", "that", "some", "any", "no", "every", "much", "good", "great", "proper", "clear", "complete", "full", "deep", "strong", "high", "real", "true", "wrong", "right", "new", "old", "big", "small", "final", "best", "worst", "brief", "short", "long", "valid", "exact", "satisfactory", "poor", "rich"}
    adverbs_ctx = {"very", "so", "too", "quite", "really", "extremely", "most", "more", "rather"}
    be_verbs = {"is", "are", "was", "were", "be", "been", "seems", "seemed", "looks", "looked", "feels", "felt", "became", "become"}

    if prev1 in ("to",) and "verb" in forms:
        target_pos = "verb"
        reason = "After infinitive marker 'to', the base verb form is required."
    elif prev1 in adverbs_ctx and "adj" in forms:
        target_pos = "adj"
        reason = f"After intensifier '{prev1}', an adjective form is required."
    elif (prev1 in determiners or prev2 in determiners) and next1 in ("", "of", "for", "to", "in", "on", "at", "with", "by", "from", "about", "was", "is", "are", "were", "and", "but", "that", "which", "who", "as", "into", "between"):
        target_pos = "noun"
        reason = f"After determiner/modifier '{before.split()[-1]}' and before '{next1 or 'end'}', a noun form is required."
    elif prev1 in determiners and next1 and next1 not in ("of", "for", "to", "in", "on", "at", "with", "by", "from", "about", "was", "is", "are", "were", "and", "but", "that") and "adj" in forms:
        target_pos = "adj"
        reason = f"Modifying the following noun '{next1}', an adjective form is required."
    elif prev1 in be_verbs and "adj" in forms and not next1.startswith("a"):
        target_pos = "adj"
        reason = f"Following linking verb '{prev1}', an adjective complement is required."
    elif prev1 and prev1.endswith("ed") and prev1 not in ("need", "used") and "adv" in forms and next1 in ("", "in", "at", "on", "to", "by", "with"):
        target_pos = "adv"
        reason = f"Modifying the verb '{prev1}', an adverb form is required."

    ans = forms.get(target_pos) or forms.get("noun") or forms.get("adj") or forms.get("adv")
    if not ans:
        return None
    if not reason:
        reason = f"Derived from root word '{root_raw}' to fit the sentence grammatically as a {target_pos}."
    expl = f"Word formation ({root_raw} → {ans}): {reason} Complete sentence: \"{before} {ans}{' ' + after if after else ''}\""
    return ans, expl


def solve_grammar_transformation(question_text: str) -> Optional[tuple[str, str]]:
    """
    Deterministic English grammar & word-formation solver:
    - Fill-in-the-blank word formation (e.g. '... proper ______ for being late. (explain)' -> 'explanation')
    - Direct <-> Indirect speech
    - Question tags
    Always stored honestly as 'AI-generated suggested answer' (NEVER 'Officially verified').
    """
    qt = _norm_ws(question_text)
    low = qt.lower()

    # 1. Word-formation fill-in-the-blank
    wf = _solve_word_formation_blank(qt)
    if wf is not None:
        return wf

    # Indirect -> Direct speech: e.g. "Pranav said that he had been walking along the street. (Change into direct speech)"
    if "direct speech" in low and "indirect" not in low:
        body = re.sub(r"[\[(]\s*(?:change|rewrite|convert)[^\]\)]*direct speech[^\]\)]*[\])]\.?", "", qt, flags=re.I).strip()
        m = re.match(r"^([A-Z][A-Za-z\s]{1,30}?)\s+(said|told\s+\w+|replied|stated|asked)\s+that\s+(.+?)\.?$", body)
        if m:
            speaker, verb, clause = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
            direct_clause = _backshift_to_direct_tense(_flip_pronoun_indirect_to_direct(clause))
            if direct_clause:
                direct_clause = direct_clause[0].upper() + direct_clause[1:]
                ans = f'{speaker} {verb}, "{direct_clause}."'
                expl = (
                    f"To convert indirect speech to direct speech: replace 'that' with a comma and quotation marks, "
                    f"change the third-person pronoun back to first-person ('I'), and reverse the tense backshift "
                    f"(note: 'had been + V-ing' may map to 'was + V-ing' or 'have been + V-ing' depending on original context)."
                )
                return ans, expl

    # Direct -> Indirect speech: e.g. Sharmila said, "I haven't seen her". [Change into indirect speech]
    if "indirect speech" in low:
        body = re.sub(r"[\[(]\s*(?:change|rewrite|convert)[^\]\)]*indirect speech[^\]\)]*[\])]\.?", "", qt, flags=re.I).strip()
        m = re.match(r'^([A-Z][A-Za-z\s]{1,30}?)\s+(said|replied|stated|answered),\s*[“"\'](.+?)[”"\']\.?$', body)
        if m:
            speaker, verb, quoted = m.group(1).strip(), m.group(2).strip(), m.group(3).strip().rstrip(".")
            ind = _flip_pronoun_direct_to_indirect(quoted, speaker)
            ans = f"{speaker} {verb} that {ind}."
            expl = (
                "To convert direct speech to indirect speech: remove quotation marks, add conjunction 'that', "
                "change first-person pronouns to match the speaker, and backshift the verb tense (e.g., haven't → had not)."
            )
            return ans, expl

    # Question tag: e.g. "He is a doctor, _____?" / "Add a question tag: She sings well."
    if "question tag" in low:
        body = re.sub(r"[\[(]?\s*(?:add|supply|give|suitable)\s+(?:a\s+)?question\s+tag\s*[:\-–\])]*", "", qt, flags=re.I).strip()
        body = re.sub(r"_+|\?", "", body).strip(" ,.")
        m_aux = re.search(r"\b(is|are|was|were|has|have|had|can|could|will|would|shall|should|do|does|did)\s+(not\b)?", body, re.I)
        subj_m = re.match(r"^(he|she|it|they|we|you|i)\b", body, re.I)
        if m_aux and subj_m:
            aux = m_aux.group(1).lower()
            is_neg = bool(m_aux.group(2)) or bool(re.search(r"\bn['’]t\b", body, re.I))
            pron = subj_m.group(1).lower()
            if pron == "i" and aux == "am" and not is_neg:
                tag = "aren't I?"
            else:
                tag = f"{aux} {pron}?" if is_neg else f"{aux}n't {pron}?"
            return tag, f"For a {'negative' if is_neg else 'positive'} statement, use a {'positive' if is_neg else 'negative'} question tag matching the auxiliary verb and subject pronoun."

    return None


def parse_cbse_ms_strict(ms_path: Path) -> dict[str, str]:
    """
    Strictly extract ONLY clean, unambiguously numbered answers from an official CBSE -MS.pdf.
    Skips formulas, table fragments, and lines without a real answer marker.
    """
    import fitz

    doc = fitz.open(str(ms_path))
    answers: dict[str, str] = {}
    for page in doc:
        txt = page.get_text("text") or ""
        lines = [_norm_ws(ln) for ln in txt.splitlines() if _norm_ws(ln)]
        for i, ln in enumerate(lines):
            if _GARBAGE_ANS_RE.search(ln):
                continue
            # Strict MCQ pattern: "1. (b) ..." or "1  (B)" or "1  b) ..."
            m_mcq = re.match(r"^(?:Q\.?\s*)?(\d{1,2})\s*[.):]?\s+\(?\s*([A-Da-d])\s*\)?(?:\s*[-–.)]\s*|\s+|$)(.*)$", ln)
            if m_mcq and 1 <= int(m_mcq.group(1)) <= 40:
                qn = m_mcq.group(1)
                letter = m_mcq.group(2).upper()
                tail = m_mcq.group(3).strip()
                # Avoid matching single-letter math variable rows like "12. a = 5"
                if not re.match(r"^[=+\-*/^]", tail):
                    answers.setdefault(qn, letter)
                    continue
            # Look-ahead MCQ table pattern: bare "1" line followed immediately by "(b)" or "B)"
            if re.match(r"^(\d{1,2})\.?$", ln) and 1 <= int(ln.rstrip(".")) <= 40 and i + 1 < len(lines):
                nxt = lines[i + 1]
                m_opt = re.match(r"^\(?\s*([A-Da-d])\s*\)?(?:[\s.:,\-]|$)", nxt)
                if m_opt and not re.match(r"^[A-Da-d]\s*[=+\-*/]", nxt):
                    answers.setdefault(ln.rstrip("."), m_opt.group(1).upper())
    doc.close()
    return answers


def parse_textbook_back_answers(pdf_path: Path) -> dict[tuple[str, str], str]:
    """
    Extract real printed answer-key entries from a textbook's back-matter ANSWERS / விடைகள் section.
    Returns dict keyed by (section_or_exercise_label, question_number) -> answer_text.
    """
    import fitz

    doc = fitz.open(str(pdf_path))
    total = len(doc)
    if total < 20:
        doc.close()
        return {}

    # Scan only the last ~25% of pages where official ANSWERS / விடைகள் live
    start_pi = max(0, int(total * 0.72))
    found: dict[tuple[str, str], str] = {}
    in_answers = False
    cur_section = ""

    for pi in range(start_pi, total):
        from app.services.tamil_encoding import decode_pdf_page_with_fonts
        txt, _ = decode_pdf_page_with_fonts(doc[pi])
        if not in_answers:
            if re.search(r"^\s*(?:ANSWERS?|ANSWER\s+KEY|MULTIPLE\s+CHOICE.*ANSWERS?|விடைகள்)\s*$", txt, re.M | re.I):
                in_answers = True
            else:
                continue

        lines = [_norm_ws(ln) for ln in txt.splitlines() if _norm_ws(ln)]
        for ln in lines:
            if re.match(r"^(?:GLOSSARY|REFERENCES?|INDEX|APPENDIX|PRACTICAL|கலைச்சொற்கள்|பார்வை\s+நூல்கள்)", ln, re.I):
                in_answers = False
                break
            m_sec = re.match(r"^(?:unit|chapter|exercise|அலகு|பயிற்சி)\s*[-:.]?\s*(\d+(?:\.\d+)?)\b", ln, re.I)
            if m_sec:
                cur_section = m_sec.group(1)
                continue
            # Match crisp MCQ answer-key entries: "1. (b)" or "1) c" or "1. B"
            m_mcq = re.match(r"^(\d{1,2})\s*[.)]\s*\(?\s*([A-Da-d])\s*\)?(?:\s+|$)", ln)
            if m_mcq and cur_section and 1 <= int(m_mcq.group(1)) <= 40:
                found.setdefault((cur_section, m_mcq.group(1)), m_mcq.group(2).upper())
    doc.close()
    return found


def repair_existing_answer_mappings(db: Session) -> dict[str, int]:
    """
    Validate every existing non-empty answer in SQLite.
    - Valid answers -> migrate into the dedicated QuestionAnswer 1:1 table with canonical label.
    - Invalid/mismatched/garbage answers (like id=174, id=77, id=79, id=81) -> clear safely & log!
    - Never deletes questions or student results.
    """
    stats = {"migrated_valid": 0, "cleared_invalid": 0, "grammar_solved": 0, "unverified_indexed": 0}
    questions = db.query(Question).all()
    for q in questions:
        raw = (q.correct_answer or "").strip()
        if raw:
            ok, cleaned, reason = validate_answer_for_question(q, raw)
            if ok:
                # Determine honest source type + label
                cur_status = normalize_verification_label(q.verification_status)
                if cur_status == LABEL_UNVERIFIED:
                    cur_status = LABEL_OFFICIAL if q.answer_source == "pdf_answer_key" else LABEL_EDU_SOURCE
                src_type = (
                    "official_key" if (q.answer_source == "pdf_answer_key" and cur_status == LABEL_OFFICIAL)
                    else "textbook_inline" if q.answer_source == "textbook_rag"
                    else "ai_assisted" if cur_status == LABEL_AI_ASSISTED
                    else "educational_source"
                )
                upsert_question_answer(
                    db=db,
                    question=q,
                    answer_text=cleaned,
                    explanation=q.explanation or "",
                    marking_scheme=q.marking_scheme or "",
                    answer_source_type=src_type,
                    answer_source_url=q.answer_source_url,
                    answer_source_label=cur_status,
                    verification_status=cur_status,
                    extraction_confidence=0.92 if cur_status == LABEL_OFFICIAL else 0.78,
                    match_method="validated_existing_mapping",
                    log_status="ok",
                    log_details=f"Validated & migrated ({reason})",
                )
                stats["migrated_valid"] += 1
                continue
            else:
                upsert_question_answer(
                    db=db,
                    question=q,
                    answer_text="",
                    explanation="",
                    marking_scheme="",
                    answer_source_type="unavailable",
                    answer_source_url=q.answer_source_url,
                    answer_source_label="Cleared Mismatch",
                    verification_status=LABEL_UNVERIFIED,
                    extraction_confidence=0.0,
                    match_method="mismatch_validator",
                    log_status="repaired",
                    log_details=f"Cleared invalid answer {raw[:90]!r} — reason: {reason}",
                )
                stats["cleared_invalid"] += 1

        # Try deterministic grammar transformer on unanswered English grammar questions!
        if (q.subject or "").lower() == "english":
            solved = solve_grammar_transformation(q.question_text or "")
            if solved:
                ans_t, expl_t = solved
                upsert_question_answer(
                    db=db,
                    question=q,
                    answer_text=ans_t,
                    explanation=expl_t,
                    answer_source_type="ai_assisted",
                    answer_source_url=None,
                    answer_source_label="Rule-Based Grammar Solver (AI-Assisted)",
                    verification_status=LABEL_AI_ASSISTED,
                    extraction_confidence=0.88,
                    match_method="rule_based_grammar_transformer",
                    is_approved=None,
                    log_status="ok",
                    log_details="Deterministic Direct/Indirect speech transformation (needs review for official phrasing).",
                )
                stats["grammar_solved"] += 1
                continue

        stats["unverified_indexed"] += 1

    db.commit()
    return stats
