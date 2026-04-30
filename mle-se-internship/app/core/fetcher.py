from __future__ import annotations

import re
from urllib.parse import urldefrag

import httpx
from bs4 import BeautifulSoup

from app.core.config import Settings, get_settings
from app.core.models import ExtractedLink, FetchedPage
from app.core.text_rules import clean_text
from app.core.url_rules import normalize_url


class PageFetcher:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def fetch(self, url: str) -> FetchedPage:
        headers = {
            "User-Agent": "Mozilla/5.0 (compatible; JapanInternshipFrontierAgent/0.1)",
            "Accept-Language": "ja,en-US;q=0.8,en;q=0.7",
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.fetch_timeout_seconds, follow_redirects=True, headers=headers) as client:
                response = await client.get(url)
            page = self._page_from_html(url, str(response.url), response.status_code, response.text)
            if page.http_status in {401, 403, 429}:
                page.status = "blocked"
            if page.status == "ok" and self._needs_browser_fallback(page):
                browser_page = await self._fetch_with_playwright(url)
                if browser_page and len(browser_page.text) > len(page.text):
                    return browser_page
            return page
        except Exception as exc:
            return FetchedPage(url=url, final_url=url, status="fetch_failed", error=str(exc))

    def _page_from_html(self, requested_url: str, final_url: str, http_status: int, html: str) -> FetchedPage:
        soup = BeautifulSoup(html or "", "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        title_node = soup.find("title")
        title = title_node.get_text(" ", strip=True) if title_node else ""
        text = clean_text(soup.get_text(" ", strip=True), 50000)
        links = extract_links(html, final_url)
        status = "ok"
        lower = text.lower()
        if _looks_login_required_page(lower, final_url):
            status = "login_required"
        return FetchedPage(
            url=requested_url,
            final_url=final_url,
            status=status,
            http_status=http_status,
            title=title,
            text=text,
            html=html,
            links=links,
        )

    def _needs_browser_fallback(self, page: FetchedPage) -> bool:
        if (self.settings.browser_fallback or "auto").lower() in {"0", "off", "false", "disabled"}:
            return False
        if (self.settings.browser_fallback or "auto").lower() in {"1", "on", "true", "always"}:
            return page.status == "ok"
        lower = page.text.lower()
        lower_html = (page.html or "").lower()
        return page.status == "ok" and (
            len(page.text) < 350
            or "enable javascript" in lower
            or "javascript is disabled" in lower
            or ("loading" in lower and len(page.links) < 3)
            or (len(page.text) < 1500 and any(token in lower_html for token in ["__next", "app-root", "data-reactroot", "window.__initial_state__"]))
        )

    async def _fetch_with_playwright(self, url: str) -> FetchedPage | None:
        try:
            from playwright.async_api import async_playwright
        except Exception:
            return None
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.goto(url, wait_until="networkidle", timeout=int(self.settings.max_render_seconds * 1000))
                await self._click_high_value_controls(page)
                html = await page.content()
                final_url = page.url
                await browser.close()
            rendered = self._page_from_html(url, final_url, 200, html)
            rendered.rendered = True
            rendered.render_method = "playwright"
            return rendered
        except Exception:
            return None

    async def _click_high_value_controls(self, page) -> None:
        positive = ["view more", "詳細", "もっと見る", "インターン", "募集", "エンジニア", "職種", "program", "course"]
        negative = ["login", "ログイン", "sign in", "submit", "送信", "apply", "応募", "entry", "エントリー", "register", "会員登録"]
        clicked = 0
        controls = await page.locator("button, [role=button], [aria-controls], [data-toggle], [data-tab]").all()
        for control in controls[:80]:
            if clicked >= self.settings.max_interactions_per_page:
                break
            try:
                text = (await control.inner_text(timeout=500)).strip()
            except Exception:
                continue
            lower = text.lower()
            if not text or any(token in lower for token in negative):
                continue
            if not any(token.lower() in lower for token in positive):
                continue
            try:
                await control.click(timeout=1000)
                clicked += 1
                await page.wait_for_timeout(250)
            except Exception:
                continue


def extract_links(html: str, base_url: str) -> list[ExtractedLink]:
    soup = BeautifulSoup(html or "", "html.parser")
    unique: dict[str, ExtractedLink] = {}

    def add_link(raw_url: str, text: str = "") -> None:
        url = normalize_url(urldefrag(raw_url or "")[0], base_url)
        if not url:
            return
        cleaned_text = clean_text(text, 160)
        if url not in unique or (cleaned_text and not unique[url].text):
            unique[url] = ExtractedLink(url=url, text=cleaned_text)

    for anchor in soup.find_all("a"):
        add_link(anchor.get("href", ""), anchor.get_text(" ", strip=True))

    for node in soup.find_all(True):
        text = node.get_text(" ", strip=True)
        for attr in ["data-href", "data-url", "data-link"]:
            add_link(node.get(attr, ""), text)
        onclick = node.get("onclick", "")
        for raw_url in _urls_from_onclick(onclick):
            add_link(raw_url, text)
    return list(unique.values())


def _looks_login_required_page(lower_text: str, final_url: str) -> bool:
    if "login required" in lower_text or "authentication required" in lower_text:
        return True
    login_only_url = any(token in (final_url or "").lower() for token in ["/login", "/signin", "/sign-in", "/mypage"])
    if not login_only_url:
        return False
    text_len = len(lower_text or "")
    if text_len > 2500:
        return False
    return any(token in lower_text for token in ["sign in", "ログイン", "会員登録", "authentication"])


def _urls_from_onclick(onclick: str) -> list[str]:
    if not onclick:
        return []
    patterns = [
        r"""(?:window\.)?location(?:\.href)?\s*=\s*['"]([^'"]+)['"]""",
        r"""(?:window\.)?location\.assign\(\s*['"]([^'"]+)['"]""",
        r"""window\.open\(\s*['"]([^'"]+)['"]""",
    ]
    urls: list[str] = []
    for pattern in patterns:
        urls.extend(match.group(1) for match in re.finditer(pattern, onclick, flags=re.I))
    return urls
