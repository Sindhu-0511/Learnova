import base64
import json
import re
import time
from pathlib import Path
from typing import Optional
import httpx
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.models import PDFDocument, TextbookChunk

# Full Tamil Unicode word regex (preserves vowel signs \u0BBE-\u0BCC and pulli \u0BCD!)
_EDU_TOKEN_RE = re.compile(r"[\u0B80-\u0BFF]+(?:\s*[\u0BBE-\u0BCD][\u0B80-\u0BFF]*)*|[A-Za-z][A-Za-z0-9'\-]{1,}|[0-9]{2,}")
_TAMIL_STOPWORDS = {
    "என்ன", "என்றால்", "என்று", "எவை", "யாவை", "எது", "எவ்வாறு", "எங்கே", "எப்போது",
    "அல்லது", "மற்றும்", "ஆகும்", "இடம்", "தருக", "எழுதுக", "குறிப்பு", "கூறுக", "விளக்குக",
    "சிறு", "குறிப்பை", "இரு", "ஒரு", "தன்", "நம்", "அதன்", "இதன்", "உள்ள", "பற்றி",
    "கொடுக்க", "அழைக்கப்படுவது", "பயன்படும்", "வகையில்", "செய்க", "விவரி", "வருக",
    "காரணம்", "பின்வரும்", "மேற்கண்ட", "கீழ்க்கண்ட", "சரியான", "விடையை", "தேர்ந்தெடுத்து",
}
_ENG_STOPWORDS = {
    "the", "is", "are", "was", "were", "and", "or", "for", "with", "that", "this",
    "from", "what", "which", "who", "whom", "where", "when", "why", "how", "write",
    "explain", "describe", "define", "state", "give", "list", "choose", "correct",
    "answer", "following", "between", "into", "about", "there", "their", "have", "has",
}


def tokenize_educational_text(text: str) -> list[str]:
    """Unicode-safe tokenizer preserving complete Tamil words (incl. vowel signs & pulli) and English/math tokens."""
    if not text:
        return []
    raw_tokens = _EDU_TOKEN_RE.findall(text.lower())
    out = []
    for tok in raw_tokens:
        tok = re.sub(r"\s+", "", tok).strip("-'")
        if len(tok) < 2:
            continue
        if tok in _ENG_STOPWORDS or tok in _TAMIL_STOPWORDS:
            continue
        out.append(tok)
    return out


def _extract_quoted_phrases(query: str) -> list[str]:
    """Extract quoted Tamil/English titles or terms like 'பிறகொரு நாள் கோடை' or 'வியர்வை வெள்ளம்'."""
    phrases = []
    for m in re.finditer(r"[‘'\"“«]+([^‘'\"”»]{3,80})[’'\"”»]+", query or ""):
        p = re.sub(r"\s+", " ", m.group(1)).strip()
        if len(p) >= 3:
            phrases.append(p)
    return phrases


def _tamil_prefix_stem(tok: str) -> str:
    """Light inflection-trimming for Tamil suffixes so 'கவிதையின்' matches 'கவிதை', 'நூல்கள்' matches 'நூல்'."""
    if not tok or not re.search(r"[\u0B80-\u0BFF]", tok):
        return tok
    if len(tok) >= 6:
        for suf in ("களின்", "களும்", "களை", "களில்", "களுடன்", "ஆகிய", "இருந்து", "உடைய", "என்ற", "த்தின்", "த்தை", "த்தில்", "த்து", "யின்", "யும்", "கள்", "ஆல்", "க்கு", "இன்", "இல்", "ஐ", "ஓடு"):
            if tok.endswith(suf) and len(tok) - len(suf) >= 3:
                return tok[:-len(suf)]
    return tok

# In-process circuit breaker so an exhausted Gemini quota (HTTP 429) never triggers repeated failing requests
_GEMINI_QUOTA_COOLDOWN_SEC = 900  # 15 minutes
_gemini_quota_exhausted_until: float = 0.0
_gemini_last_error_reason: str = ""


def _mark_gemini_quota_exhausted(reason: str) -> None:
    global _gemini_quota_exhausted_until, _gemini_last_error_reason
    _gemini_quota_exhausted_until = time.monotonic() + _GEMINI_QUOTA_COOLDOWN_SEC
    _gemini_last_error_reason = reason[:180]


def has_secondary_ai_configured() -> bool:
    """True only when a secondary OpenAI-compatible provider is explicitly configured."""
    prov = settings.SECONDARY_AI_PROVIDER.strip().lower()
    if not prov:
        return False
    if prov == "ollama":
        return bool(settings.SECONDARY_AI_BASE_URL.strip() and settings.SECONDARY_AI_MODEL.strip())
    return bool(
        settings.SECONDARY_AI_API_KEY.strip()
        and settings.SECONDARY_AI_BASE_URL.strip()
        and settings.SECONDARY_AI_MODEL.strip()
    )


def get_secondary_provider_info() -> Optional[dict]:
    if not has_secondary_ai_configured():
        return None
    prov = settings.SECONDARY_AI_PROVIDER.strip().lower()
    return {
        "provider": prov,
        "base_url": settings.SECONDARY_AI_BASE_URL.strip().rstrip("/"),
        "model": settings.SECONDARY_AI_MODEL.strip(),
        "api_key": settings.SECONDARY_AI_API_KEY.strip(),
    }


def is_ai_temporarily_unavailable() -> bool:
    if settings.AI_PROVIDER.lower() != "gemini":
        return False
    # If a secondary provider is configured, AI remains available via fallback
    if has_secondary_ai_configured():
        return False
    return time.monotonic() < _gemini_quota_exhausted_until


def _is_gemini_in_cooldown() -> bool:
    return time.monotonic() < _gemini_quota_exhausted_until


def get_ai_quota_status() -> dict:
    """Return non-secret operational status for AI generation (never exposes API keys)."""
    provider = settings.AI_PROVIDER.lower()
    secondary_configured = has_secondary_ai_configured()
    secondary_name = settings.SECONDARY_AI_PROVIDER.strip().lower() if secondary_configured else None
    if not has_ai_credentials() and not secondary_configured:
        return {
            "provider": provider,
            "secondary_provider": None,
            "configured": False,
            "available": False,
            "status": "unconfigured",
            "message": "AI generation is not configured; textbook and verified external answers remain available.",
        }
    if provider == "gemini" and _is_gemini_in_cooldown():
        retry_in = max(1, int(_gemini_quota_exhausted_until - time.monotonic()))
        if secondary_configured:
            return {
                "provider": provider,
                "secondary_provider": secondary_name,
                "configured": True,
                "available": True,
                "status": "fallback_active",
                "retry_after_seconds": retry_in,
                "message": f"Primary Gemini quota exhausted; secondary provider '{secondary_name}' is active for fallback.",
            }
        return {
            "provider": provider,
            "secondary_provider": None,
            "configured": True,
            "available": False,
            "status": "quota_exhausted",
            "retry_after_seconds": retry_in,
            "message": "AI generation is temporarily unavailable (quota exhausted). Textbook and verified external answer retrieval remain fully operational.",
        }
    return {
        "provider": provider,
        "secondary_provider": secondary_name,
        "configured": True,
        "available": True,
        "status": "available",
        "message": "AI generation available.",
    }


def retrieve_relevant_chunks(
    db: Session,
    board: str,
    standard: str,
    medium: str,
    subject: str,
    query: str,
    chapter_id: Optional[int] = None,
    top_k: int = 4,
    allow_cross_chapter: bool = True,
    allow_cross_standard_language_fallback: bool = False,
) -> list[TextbookChunk]:
    """
    Retrieve top-k official textbook chunks using Tamil-Unicode-safe tokenization,
    quoted-phrase boosting, Tamil light stemming, and TF-IDF cosine similarity.
    - Strictly scoped to (board, standard, medium, subject) by default.
    - For PYQs / questions whose chapter_id has 0 textbook chunks, falls back across
      chapters of the same textbook subject when allow_cross_chapter=True.
    - For language subjects (Tamil/English), optionally checks sibling standards
      only when primary standard yields weak or zero hits (e.g. reused 10th question
      appearing in a 12th paper).
    Never mixes boards or unrelated subjects.
    """
    from app.services.tamil_encoding import detect_text_encoding

    subj_low = (subject or "").strip().lower()
    is_lang_subj = subj_low in ("tamil", "english")

    def _query_chunks(std: Optional[str], ch_id: Optional[int], restrict_medium: bool = True) -> list[TextbookChunk]:
        q = (
            db.query(TextbookChunk)
            .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
            .filter(
                PDFDocument.status == "Completed",
                PDFDocument.validation_status != "rejected",
                PDFDocument.material_category == "textbook",
                TextbookChunk.board == board,
                func.lower(TextbookChunk.subject) == subj_low,
            )
        )
        if std is not None:
            q = q.filter(TextbookChunk.standard == std)
        if restrict_medium and not is_lang_subj:
            q = q.filter(TextbookChunk.medium == medium)
        elif restrict_medium and is_lang_subj:
            # Language textbooks (Tamil/English) serve both mediums
            pass
        if ch_id is not None:
            q = q.filter(TextbookChunk.chapter_id == ch_id)
        rows = q.all()
        if not rows:
            # Fallback to any Completed PDF chunks (for uploaded chapter PDFs without material_category='textbook')
            q2 = (
                db.query(TextbookChunk)
                .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
                .filter(
                    PDFDocument.status == "Completed",
                    PDFDocument.validation_status != "rejected",
                    TextbookChunk.board == board,
                    func.lower(TextbookChunk.subject) == subj_low,
                )
            )
            if std is not None:
                q2 = q2.filter(TextbookChunk.standard == std)
            if restrict_medium and not is_lang_subj:
                q2 = q2.filter(TextbookChunk.medium == medium)
            if ch_id is not None:
                q2 = q2.filter(TextbookChunk.chapter_id == ch_id)
            rows = q2.all()
        if not rows:
            return []
        clean_rows = [
            c for c in rows
            if detect_text_encoding(c.content) not in ("vanavil_avvaiyar", "bamini", "corrupted_regional", "corrupted_unknown")
        ]
        return clean_rows or rows

    def _rank_chunks(chunk_list: list[TextbookChunk], q_text: str) -> list[tuple[float, TextbookChunk]]:
        if not chunk_list or not (q_text or "").strip():
            return [(0.0, c) for c in chunk_list[:top_k]]

        q_low = re.sub(r"\s+", " ", q_text.lower()).strip()
        phrases = _extract_quoted_phrases(q_text)
        q_tokens = tokenize_educational_text(q_text)
        q_stems = {_tamil_prefix_stem(t) for t in q_tokens}
        q_stem_text = " ".join(_tamil_prefix_stem(t) for t in q_tokens)

        corpus_stemmed = []
        phrase_scores = []
        for c in chunk_list:
            c_txt = c.content or ""
            c_low = re.sub(r"\s+", " ", c_txt.lower())
            c_toks = tokenize_educational_text(c_txt)
            c_stems_list = [_tamil_prefix_stem(t) for t in c_toks]
            corpus_stemmed.append(" ".join(c_stems_list))
            # Exact quoted phrase boost (huge win for poem titles, literary terms, grammar quotes!)
            p_boost = 0.0
            for ph in phrases:
                ph_l = ph.lower()
                if ph_l in c_low:
                    p_boost += 2.2
                else:
                    # Also match stem words of the phrase sitting close together
                    ph_stems = [_tamil_prefix_stem(t) for t in tokenize_educational_text(ph)]
                    if ph_stems and all(ps in c_stems_list for ps in ph_stems):
                        p_boost += 1.1
            # Stem overlap boost
            c_stem_set = set(c_stems_list)
            ov = len(q_stems & c_stem_set) / max(1, len(q_stems)) if q_stems else 0.0
            phrase_scores.append(p_boost + ov * 0.9)

        # Tamil-Unicode-safe TF-IDF cosine similarity (custom tokenizer prevents splitting Tamil combining marks!)
        tfidf_scores = [0.0] * len(chunk_list)
        if q_stem_text:
            try:
                vec = TfidfVectorizer(tokenizer=str.split, token_pattern=None, lowercase=False, min_df=1)
                mat = vec.fit_transform(corpus_stemmed + [q_stem_text])
                tfidf_scores = cosine_similarity(mat[-1], mat[:-1]).flatten().tolist()
            except ValueError:
                pass

        scored = []
        for idx, c in enumerate(chunk_list):
            total_score = float(tfidf_scores[idx]) + float(phrase_scores[idx])
            scored.append((total_score, c))
        scored.sort(key=lambda x: x[0], reverse=True)
        return scored

    # 1. Try exact chapter_id first (if provided)
    chunks = _query_chunks(standard, chapter_id) if chapter_id is not None else []
    # 2. If 0 textbook chunks for that chapter_id (e.g. PYQ dummy chapter!), search entire subject textbook
    if not chunks and allow_cross_chapter:
        chunks = _query_chunks(standard, None)

    ranked = _rank_chunks(chunks, query)
    # 3. For language subjects (Tamil/English), if primary standard had NO strong hit (< 0.45), also inspect sibling TN standards
    if allow_cross_standard_language_fallback and is_lang_subj:
        best_score = ranked[0][0] if ranked else 0.0
        if best_score < 0.45:
            all_std_chunks = _query_chunks(None, None)
            all_ranked = _rank_chunks(all_std_chunks, query)
            if all_ranked and all_ranked[0][0] > best_score + 0.15:
                return [c for _, c in all_ranked[:top_k]]

    return [c for _, c in ranked[:top_k]]


def has_ai_credentials() -> bool:
    if settings.AI_PROVIDER.lower() == "gemini":
        return bool(settings.GEMINI_API_KEY.strip())
    return bool(settings.AI_API_KEY.strip())


async def _call_openai_compat_json(base_url: str, api_key: str, model: str, system_prompt: str, user_prompt: str) -> dict:
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    payload = {
        "model": model,
        "temperature": 0.2,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)


async def call_ai_json(system_prompt: str, user_prompt: str) -> Optional[dict]:
    if not has_ai_credentials() and not has_secondary_ai_configured():
        return None
    if is_ai_temporarily_unavailable():
        return None

    async with httpx.AsyncClient(timeout=40.0) as client:
        if settings.AI_PROVIDER.lower() == "gemini" and has_ai_credentials() and not _is_gemini_in_cooldown():
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{settings.GEMINI_MODEL}:generateContent"
            )
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [{"text": f"{system_prompt}\n\n{user_prompt}"}],
                    }
                ],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
            }
            resp = await client.post(url, headers={"x-goog-api-key": settings.GEMINI_API_KEY}, json=payload)
            if resp.status_code == 429 or "RESOURCE_EXHAUSTED" in resp.text:
                _mark_gemini_quota_exhausted(f"HTTP {resp.status_code}")
                sec = get_secondary_provider_info()
                if sec:
                    return await _call_openai_compat_json(sec["base_url"], sec["api_key"], sec["model"], system_prompt, user_prompt)
                raise RuntimeError("AI generation temporarily unavailable (Gemini quota exhausted HTTP 429).")
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:220]}")
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)

    if settings.AI_PROVIDER.lower() == "gemini":
        sec = get_secondary_provider_info()
        if sec:
            return await _call_openai_compat_json(sec["base_url"], sec["api_key"], sec["model"], system_prompt, user_prompt)
        return None

    return await _call_openai_compat_json(
        settings.AI_BASE_URL,
        settings.AI_API_KEY or settings.OPENAI_API_KEY,
        settings.AI_MODEL,
        system_prompt,
        user_prompt,
    )


async def call_vision_ai_json(system_prompt: str, user_prompt: str, image_paths: list[Path]) -> Optional[dict]:
    """Send handwritten answer images + evaluation prompt to Vision AI (OpenAI or Gemini)."""
    if not has_ai_credentials() or not image_paths or is_ai_temporarily_unavailable():
        return None

    encoded_images = []
    for p in image_paths:
        if not p.exists():
            continue
        ext = p.suffix.lower().lstrip(".")
        mime = "image/png" if ext == "png" else "image/jpeg"
        b64 = base64.b64encode(p.read_bytes()).decode("utf-8")
        encoded_images.append((mime, b64))

    if not encoded_images:
        return None

    async with httpx.AsyncClient(timeout=60.0) as client:
        if settings.AI_PROVIDER.lower() == "gemini":
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{settings.GEMINI_MODEL}:generateContent"
            )
            parts = [{"text": f"{system_prompt}\n\n{user_prompt}"}]
            for mime, b64 in encoded_images:
                parts.append({"inline_data": {"mime_type": mime, "data": b64}})
            payload = {
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
            }
            resp = await client.post(url, headers={"x-goog-api-key": settings.GEMINI_API_KEY}, json=payload)
            if resp.status_code == 429 or "RESOURCE_EXHAUSTED" in resp.text:
                _mark_gemini_quota_exhausted(f"Vision HTTP {resp.status_code}")
                raise RuntimeError("AI Vision evaluation temporarily unavailable (Gemini quota exhausted HTTP 429).")
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini Vision API HTTP {resp.status_code}: {resp.text[:220]}")
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)

        url = f"{settings.AI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.AI_API_KEY}"}
        content_parts: list[dict] = [{"type": "text", "text": user_prompt}]
        for mime, b64 in encoded_images:
            content_parts.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            })
        payload = {
            "model": settings.AI_MODEL,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content_parts},
            ],
        }
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)


async def generate_rag_questions_from_chunks(
    chunks: list[TextbookChunk],
    board: str,
    standard: str,
    medium: str,
    subject: str,
    chapter_name: str,
    question_type: str,
    count: int,
) -> list[dict]:
    if not chunks or not has_ai_credentials() or count <= 0:
        return []

    marks_map = {"MCQ": 1, "1_mark": 1, "2_mark": 2, "3_mark": 3, "5_mark": 5}
    marks = marks_map.get(question_type, 1)
    context_text = "\n\n---\n\n".join(c.content for c in chunks[:5])

    system_prompt = (
        "You are an expert school exam setter for 10th, 11th, and 12th standard students. "
        "Generate questions ONLY from the provided textbook excerpt. Do not invent facts outside the excerpt. "
        "For Tamil content, ALWAYS output clean UTF-8 Tamil Unicode (never legacy fonts like Bamini or Vanavil), "
        "preserving English technical terms, acronyms, symbols, and numbers untouched. "
        "For Mathematics, use clean LaTeX where helpful (e.g. $x^2 + y^2$, $\\frac{a}{b}$, $\\sqrt{25}$). "
        "Return strict JSON: {\"questions\": [{\"question_text\": str, \"options\": {\"A\": str, \"B\": str, \"C\": str, \"D\": str} or null, "
        "\"correct_answer\": str, \"marking_scheme\": str, \"keywords\": [str], \"explanation\": str, \"topic\": str}]}"
    )
    user_prompt = (
        f"Board: {board} | Standard: {standard} | Medium: {medium} | Subject: {subject} | Chapter: {chapter_name}\n"
        f"Question Type: {question_type} ({marks} mark(s))\nCount: {count}\n\n"
        f"Textbook Excerpt:\n{context_text}"
    )

    try:
        parsed = await call_ai_json(system_prompt, user_prompt)
        if not parsed or "questions" not in parsed:
            return []
        from app.services.tamil_encoding import validate_question_text

        results = []
        for item in parsed["questions"][:count]:
            qt = item.get("question_text", "").strip()
            opts = item.get("options") if question_type == "MCQ" else None
            ca = str(item.get("correct_answer", "")).strip()
            if not qt or not ca:
                continue
            v = validate_question_text(qt, options=opts, correct_answer=ca, medium=medium, subject=subject)
            if not v.is_valid:
                continue
            results.append({
                "question_type": question_type,
                "marks": marks,
                "question_text": qt,
                "options": opts,
                "correct_answer": ca,
                "marking_scheme": item.get("marking_scheme", ""),
                "keywords": item.get("keywords", []),
                "explanation": item.get("explanation", ""),
                "topic": item.get("topic", "General"),
                "source_type": "ai_rag_generated",
                "encoding_status": v.encoding_status,
            })
        return results
    except Exception:
        return []
