import json
from typing import Optional

import httpx
import truststore

from app.config import settings
from app.services.rag_engine import has_ai_credentials as _rag_has_ai_credentials

truststore.inject_into_ssl()


def effective_ai_api_key() -> str:
    provider = (settings.AI_PROVIDER or "openai").strip().lower()
    if provider == "gemini":
        return settings.GEMINI_API_KEY.strip()
    return (settings.AI_API_KEY or settings.OPENAI_API_KEY).strip()


def has_llm_credentials() -> bool:
    return bool(effective_ai_api_key()) or _rag_has_ai_credentials()


def active_llm_provider_info() -> dict:
    provider = (settings.AI_PROVIDER or "openai").strip().lower()
    configured = has_llm_credentials()
    model = settings.GEMINI_MODEL if provider == "gemini" else settings.AI_MODEL
    return {
        "provider": provider if configured else "deterministic_offline",
        "model": model if configured else "rule_based",
        "configured": configured,
    }


async def call_llm_json(
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float = 0.2,
    timeout_s: float = 40.0,
) -> Optional[dict]:
    """
    Wrapper around SmartLearn's OpenAI/Gemini HTTP calls with truststore TLS,
    configurable temperature & timeout, and safe JSON parsing.
    Returns None gracefully when no API key is configured (offline/deterministic mode).
    """
    api_key = effective_ai_api_key()
    if not api_key:
        return None

    provider = (settings.AI_PROVIDER or "openai").strip().lower()
    if provider == "gemini":
        from app.services.rag_engine import _mark_gemini_quota_exhausted, is_ai_temporarily_unavailable
        if is_ai_temporarily_unavailable():
            return None
    async with httpx.AsyncClient(timeout=timeout_s, verify=True) as client:
        if provider == "gemini":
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
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "temperature": float(temperature),
                },
            }
            resp = await client.post(url, headers={"x-goog-api-key": api_key}, json=payload)
            if resp.status_code == 429 or "RESOURCE_EXHAUSTED" in resp.text:
                _mark_gemini_quota_exhausted(f"Supervisor HTTP {resp.status_code}")
                return None
            resp.raise_for_status()
            data = resp.json()
            text = data["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text)

        url = f"{settings.AI_BASE_URL.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
        payload = {
            "model": settings.AI_MODEL,
            "temperature": float(temperature),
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
