import base64
import json
import time
from pathlib import Path
from typing import Optional
import httpx
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sqlalchemy.orm import Session

from app.config import settings
from app.models import PDFDocument, TextbookChunk

# In-process circuit breaker so an exhausted Gemini quota (HTTP 429) never triggers repeated failing requests
_GEMINI_QUOTA_COOLDOWN_SEC = 900  # 15 minutes
_gemini_quota_exhausted_until: float = 0.0
_gemini_last_error_reason: str = ""


def _mark_gemini_quota_exhausted(reason: str) -> None:
    global _gemini_quota_exhausted_until, _gemini_last_error_reason
    _gemini_quota_exhausted_until = time.monotonic() + _GEMINI_QUOTA_COOLDOWN_SEC
    _gemini_last_error_reason = reason[:180]


def is_ai_temporarily_unavailable() -> bool:
    if settings.AI_PROVIDER.lower() != "gemini":
        return False
    return time.monotonic() < _gemini_quota_exhausted_until


def get_ai_quota_status() -> dict:
    """Return non-secret operational status for AI generation (never exposes API keys)."""
    provider = settings.AI_PROVIDER.lower()
    if not has_ai_credentials():
        return {
            "provider": provider,
            "configured": False,
            "available": False,
            "status": "unconfigured",
            "message": "AI generation is not configured; textbook and verified external answers remain available.",
        }
    if is_ai_temporarily_unavailable():
        retry_in = max(1, int(_gemini_quota_exhausted_until - time.monotonic()))
        return {
            "provider": provider,
            "configured": True,
            "available": False,
            "status": "quota_exhausted",
            "retry_after_seconds": retry_in,
            "message": "AI generation is temporarily unavailable (quota exhausted). Textbook and verified external answer retrieval remain fully operational.",
        }
    return {
        "provider": provider,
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
) -> list[TextbookChunk]:
    """
    Retrieve top-k textbook chunks strictly scoped to (board, standard, medium, subject, optional chapter_id).
    Never mixes content across boards, standards, mediums, or subjects.
    """
    q = (
        db.query(TextbookChunk)
        .join(PDFDocument, TextbookChunk.pdf_id == PDFDocument.id)
        .filter(
            PDFDocument.status == "Completed",
            PDFDocument.validation_status != "rejected",
            TextbookChunk.board == board,
            TextbookChunk.standard == standard,
            TextbookChunk.medium == medium,
            TextbookChunk.subject == subject,
        )
    )
    if chapter_id is not None:
        q = q.filter(TextbookChunk.chapter_id == chapter_id)

    chunks = q.all()
    if not chunks:
        return []
    # Prefer clean UTF-8 Unicode chunks over legacy-corrupted ones when generating explanations/questions
    from app.services.tamil_encoding import detect_text_encoding
    clean_chunks = [c for c in chunks if detect_text_encoding(c.content) not in ("vanavil_avvaiyar", "bamini", "corrupted_regional", "corrupted_unknown")]
    if clean_chunks:
        chunks = clean_chunks
    if len(chunks) <= top_k or not query.strip():
        return chunks[:top_k]

    corpus = [c.content for c in chunks]
    vectorizer = TfidfVectorizer(stop_words="english")
    try:
        tfidf_matrix = vectorizer.fit_transform(corpus + [query])
    except ValueError:
        return chunks[:top_k]

    sims = cosine_similarity(tfidf_matrix[-1], tfidf_matrix[:-1]).flatten()
    ranked_indices = sims.argsort()[::-1][:top_k]
    return [chunks[int(idx)] for idx in ranked_indices]


def has_ai_credentials() -> bool:
    if settings.AI_PROVIDER.lower() == "gemini":
        return bool(settings.GEMINI_API_KEY.strip())
    return bool(settings.AI_API_KEY.strip())


async def call_ai_json(system_prompt: str, user_prompt: str) -> Optional[dict]:
    if not has_ai_credentials() or is_ai_temporarily_unavailable():
        return None

    async with httpx.AsyncClient(timeout=40.0) as client:
        if settings.AI_PROVIDER.lower() == "gemini":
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
                raise RuntimeError("AI generation temporarily unavailable (Gemini quota exhausted HTTP 429).")
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini API HTTP {resp.status_code}: {resp.text[:220]}")
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)

        url = f"{settings.AI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.AI_API_KEY}"}
        payload = {
            "model": settings.AI_MODEL,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        text = data["choices"][0]["message"]["content"]
        return json.loads(text)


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
