from typing import Protocol

import httpx
import truststore

from app.config import settings
from app.services.external_research import validate_safe_external_url_async

truststore.inject_into_ssl()


class WebSearchProvider(Protocol):
    name: str
    enabled: bool

    async def search(self, query: str, max_results: int = 5) -> list[dict]:
        ...


class NullSearchProvider:
    """Default offline/no-key search provider."""

    name = "none"
    enabled = False

    async def search(self, query: str, max_results: int = 5) -> list[dict]:
        return []


class TavilyHttpSearchProvider:
    """
    Optional Tavily HTTP search provider using existing httpx + truststore.
    Calls fixed https://api.tavily.com/search with no PII, caps snippets to 1200 chars
    and max_results to 5, and SSRF-validates returned result URLs.
    """

    name = "tavily"
    ENDPOINT = "https://api.tavily.com/search"

    def __init__(self, api_key: str):
        self._api_key = (api_key or "").strip()
        self.enabled = bool(self._api_key)

    async def search(self, query: str, max_results: int = 5) -> list[dict]:
        if not self.enabled or not (query or "").strip():
            return []
        safe_max = max(1, min(int(max_results), 5))
        # Validate fixed endpoint with require_allowlist=False (still blocks private/loopback/metadata IPs)
        await validate_safe_external_url_async(self.ENDPOINT, require_allowlist=False)
        payload = {
            "api_key": self._api_key,
            "query": query.strip()[:300],
            "max_results": safe_max,
            "search_depth": "basic",
            "include_answer": False,
        }
        async with httpx.AsyncClient(timeout=20.0, verify=True) as client:
            resp = await client.post(self.ENDPOINT, json=payload)
            resp.raise_for_status()
            data = resp.json()

        results: list[dict] = []
        for item in (data.get("results") or [])[:safe_max]:
            raw_url = str(item.get("url") or "").strip()
            if not raw_url:
                continue
            try:
                safe_url = await validate_safe_external_url_async(raw_url, require_allowlist=False)
            except ValueError:
                continue
            snippet = str(item.get("content") or "")[:1200]
            results.append({
                "title": str(item.get("title") or "")[:240],
                "url": safe_url,
                "snippet": snippet,
            })
        return results


def get_search_provider() -> WebSearchProvider:
    provider = (settings.WEB_SEARCH_PROVIDER or "none").strip().lower()
    if provider == "tavily" and settings.TAVILY_API_KEY.strip():
        return TavilyHttpSearchProvider(settings.TAVILY_API_KEY)
    return NullSearchProvider()
