from __future__ import annotations

from urllib.parse import parse_qs, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup

from app.core.config import Settings, get_settings
from app.core.models import SearchResult
from app.core.url_rules import normalize_url


class SearchUnavailable(RuntimeError):
    pass


class SearchClient:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def search_many(self, queries: list[str], limit_per_query: int = 5) -> list[SearchResult]:
        merged: dict[str, SearchResult] = {}
        errors: list[str] = []
        for query in queries:
            try:
                for item in await self.search(query, limit=limit_per_query):
                    normalized = normalize_url(item.url)
                    if normalized and normalized not in merged:
                        item.url = normalized
                        merged[normalized] = item
            except SearchUnavailable as exc:
                errors.append(str(exc))
        if not merged and errors:
            raise SearchUnavailable("; ".join(errors))
        return list(merged.values())

    async def search(self, query: str, limit: int = 5) -> list[SearchResult]:
        provider = self.settings.search_provider.lower()
        if provider == "brave":
            return await self._brave(query, limit)
        if provider == "bing":
            return await self._bing(query, limit)
        if provider == "serpapi":
            return await self._serpapi(query, limit)
        if provider == "tavily":
            return await self._tavily(query, limit)
        if provider in {"ddg", "ddg_html", "duckduckgo"}:
            return await self._duckduckgo_html(query, limit)
        raise SearchUnavailable(f"Unsupported SEARCH_PROVIDER={provider}")

    async def _brave(self, query: str, limit: int) -> list[SearchResult]:
        if not self.settings.brave_api_key:
            raise SearchUnavailable("BRAVE_SEARCH_API_KEY is not set")
        headers = {"X-Subscription-Token": self.settings.brave_api_key}
        params = {"q": query, "count": limit, "country": "jp", "search_lang": "en"}
        async with httpx.AsyncClient(timeout=20, headers=headers) as client:
            response = await client.get("https://api.search.brave.com/res/v1/web/search", params=params)
            response.raise_for_status()
        return [
            SearchResult(title=item.get("title", ""), url=item.get("url", ""), snippet=item.get("description", ""), provider="brave")
            for item in response.json().get("web", {}).get("results", [])[:limit]
            if item.get("url")
        ]

    async def _bing(self, query: str, limit: int) -> list[SearchResult]:
        if not self.settings.bing_api_key:
            raise SearchUnavailable("BING_SEARCH_API_KEY is not set")
        headers = {"Ocp-Apim-Subscription-Key": self.settings.bing_api_key}
        params = {"q": query, "count": limit, "mkt": "ja-JP"}
        async with httpx.AsyncClient(timeout=20, headers=headers) as client:
            response = await client.get("https://api.bing.microsoft.com/v7.0/search", headers=headers, params=params)
            response.raise_for_status()
        return [
            SearchResult(title=item.get("name", ""), url=item.get("url", ""), snippet=item.get("snippet", ""), provider="bing")
            for item in response.json().get("webPages", {}).get("value", [])[:limit]
            if item.get("url")
        ]

    async def _serpapi(self, query: str, limit: int) -> list[SearchResult]:
        if not self.settings.serpapi_api_key:
            raise SearchUnavailable("SERPAPI_API_KEY is not set")
        params = {"engine": "google", "q": query, "api_key": self.settings.serpapi_api_key, "hl": "ja", "gl": "jp", "num": limit}
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get("https://serpapi.com/search.json", params=params)
            response.raise_for_status()
        return [
            SearchResult(title=item.get("title", ""), url=item.get("link", ""), snippet=item.get("snippet", ""), provider="serpapi")
            for item in response.json().get("organic_results", [])[:limit]
            if item.get("link")
        ]

    async def _tavily(self, query: str, limit: int) -> list[SearchResult]:
        if not self.settings.tavily_api_key:
            raise SearchUnavailable("TAVILY_API_KEY is not set")
        payload = {"api_key": self.settings.tavily_api_key, "query": query, "max_results": limit, "search_depth": "basic"}
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post("https://api.tavily.com/search", json=payload)
            response.raise_for_status()
        return [
            SearchResult(title=item.get("title", ""), url=item.get("url", ""), snippet=item.get("content", ""), provider="tavily")
            for item in response.json().get("results", [])[:limit]
            if item.get("url")
        ]

    async def _duckduckgo_html(self, query: str, limit: int) -> list[SearchResult]:
        url = f"https://duckduckgo.com/html/?q={quote_plus(query)}"
        headers = {"User-Agent": "Mozilla/5.0 internship-research-bot/0.1"}
        async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers=headers) as client:
            response = await client.get(url)
            response.raise_for_status()
        soup = BeautifulSoup(response.text, "html.parser")
        results: list[SearchResult] = []
        for item in soup.select(".result"):
            link = item.select_one(".result__a")
            if not link:
                continue
            href = link.get("href", "")
            title = link.get_text(" ", strip=True)
            snippet_node = item.select_one(".result__snippet")
            snippet = snippet_node.get_text(" ", strip=True) if snippet_node else ""
            normalized = normalize_url(_decode_duckduckgo_href(href))
            if normalized:
                results.append(SearchResult(title=title, url=normalized, snippet=snippet, provider="ddg_html"))
            if len(results) >= limit:
                break
        return results


def _decode_duckduckgo_href(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg", [""])[0]
        return unquote(target) if target else href
    return href


def search_status(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    return {
        "provider": settings.search_provider,
        "configured": {
            "brave": bool(settings.brave_api_key),
            "bing": bool(settings.bing_api_key),
            "serpapi": bool(settings.serpapi_api_key),
            "tavily": bool(settings.tavily_api_key),
            "ddg_html": True,
        },
    }
