from __future__ import annotations

import json
import re
from urllib.parse import urldefrag

from bs4 import BeautifulSoup, Tag

from app.core.config import Settings, get_settings
from app.core.fetcher import extract_links
from app.core.models import CandidateAction, DigestLink, ExtractedLink, FetchedPage, PageBlock, PageDigest
from app.core.scorer import EvidenceScorer
from app.core.text_rules import CLOSED_TERMS, OPEN_TERMS, clean_text, contains_any
from app.core.url_rules import normalize_url


NOISE_SELECTORS = [
    "script",
    "style",
    "noscript",
    "svg",
    "header",
    "footer",
    "nav",
    "aside",
    "form[role='search']",
    "[aria-label*='breadcrumb']",
    "[class*='breadcrumb']",
    "[class*='cookie']",
    "[id*='cookie']",
    "[class*='language']",
    "[id*='language']",
    "[class*='search']",
    "[id*='search']",
    "[class*='sns']",
    "[class*='share']",
]


BLOCK_SELECTORS = [
    "article",
    "section",
    "li",
    "tr",
    "div[class*='card']",
    "div[class*='item']",
    "div[class*='program']",
    "div[class*='course']",
    "div[class*='event']",
]


class PageDigestBuilder:
    def __init__(self, settings: Settings | None = None, scorer: EvidenceScorer | None = None) -> None:
        self.settings = settings or get_settings()
        self.scorer = scorer or EvidenceScorer()

    def build(self, page: FetchedPage) -> PageDigest:
        soup = BeautifulSoup(page.html or "", "html.parser")
        noise_removed = _remove_noise(soup)
        blocks = self._extract_blocks(soup, page.final_url)
        if not blocks and page.text:
            blocks = [self._block_from_text("page-text", page.title, page.text, page.links, page.final_url)]
        high_signal_blocks = sorted(
            [block for block in blocks if block.score >= 0.25 and not block.noise],
            key=lambda item: item.score,
            reverse=True,
        )[: self.settings.digest_top_blocks]
        candidate_links = self._candidate_links(page, high_signal_blocks)
        candidate_actions = self._candidate_actions(soup)
        open_signals = _signals(page.text, OPEN_TERMS, page.final_url)
        closed_signals = _signals(page.text, CLOSED_TERMS, page.final_url)
        uncertainties = _uncertainties(page, high_signal_blocks, candidate_links)
        network_json_candidates = _embedded_json_candidates(page.html)
        return PageDigest(
            url=page.url,
            final_url=page.final_url,
            title=page.title,
            rendered=page.rendered,
            render_method=page.render_method,
            page_text_chars=len(page.text or ""),
            high_signal_blocks=high_signal_blocks,
            candidate_links=candidate_links,
            candidate_actions=candidate_actions,
            open_signals=open_signals,
            closed_signals=closed_signals,
            noise_removed=noise_removed[:40],
            network_json_candidates=network_json_candidates[:10],
            uncertainties=uncertainties,
        )

    def _extract_blocks(self, soup: BeautifulSoup, base_url: str) -> list[PageBlock]:
        nodes: list[Tag] = []
        for selector in BLOCK_SELECTORS:
            nodes.extend(node for node in soup.select(selector) if isinstance(node, Tag))
        if not nodes:
            nodes = [node for node in soup.find_all(["main", "body"]) if isinstance(node, Tag)]
        blocks: list[PageBlock] = []
        seen_text: set[str] = set()
        for index, node in enumerate(nodes[:240]):
            text = clean_text(node.get_text(" ", strip=True), 1600)
            if len(text) < 24:
                continue
            key = text[:240].lower()
            if key in seen_text:
                continue
            seen_text.add(key)
            heading = _nearest_heading(node)
            links = _links_from_node(node, base_url)
            blocks.append(self._block_from_text(f"block-{index}", heading, text, links, base_url))
        return blocks

    def _block_from_text(self, block_id: str, heading: str, text: str, links: list[ExtractedLink], url: str) -> PageBlock:
        result = self.scorer.score_text(f"{heading} {text} {' '.join(link.text + ' ' + link.url for link in links)}", url)
        return PageBlock(
            block_id=block_id,
            heading=clean_text(heading, 180),
            text=clean_text(text, 1600),
            links=links[:12],
            score=result.score,
            reasons=result.reasons,
            noise=result.noise,
        )

    def _candidate_links(self, page: FetchedPage, blocks: list[PageBlock]) -> list[DigestLink]:
        by_url: dict[str, DigestLink] = {}
        contextual_links: list[tuple[ExtractedLink, str]] = []
        for block in blocks:
            for link in block.links:
                contextual_links.append((link, f"{block.heading} {block.text[:500]}"))
        for link in page.links:
            contextual_links.append((link, "page link"))
        for link, context in contextual_links:
            url = normalize_url(urldefrag(link.url or "")[0], page.final_url)
            if not url:
                continue
            score = self.scorer.score_link(url, link.text, context)
            item = DigestLink(
                url=url,
                text=clean_text(link.text, 180),
                context=clean_text(context, 500),
                score=score.score,
                reasons=score.reasons,
                accepted=score.score >= self.settings.min_link_score and not score.noise,
            )
            current = by_url.get(url)
            if current is None or item.score > current.score:
                by_url[url] = item
        return sorted(by_url.values(), key=lambda item: item.score, reverse=True)[: self.settings.digest_top_links]

    def _candidate_actions(self, soup: BeautifulSoup) -> list[CandidateAction]:
        actions: list[CandidateAction] = []
        for index, node in enumerate(soup.select("button, [role='button'], [aria-controls], [data-toggle], [data-tab]")[:80]):
            if not isinstance(node, Tag):
                continue
            text = clean_text(node.get_text(" ", strip=True), 160)
            if not text:
                continue
            result = self.scorer.score_text(text)
            if result.score < self.settings.min_link_score:
                continue
            actions.append(
                CandidateAction(
                    text=text,
                    selector=_simple_selector(node, index),
                    role=str(node.get("role") or node.name or ""),
                    score=result.score,
                    reasons=result.reasons,
                )
            )
        return sorted(actions, key=lambda item: item.score, reverse=True)[: self.settings.max_interactions_per_page]


def build_page_digest(page: FetchedPage, settings: Settings | None = None) -> PageDigest:
    return PageDigestBuilder(settings).build(page)


def _remove_noise(soup: BeautifulSoup) -> list[str]:
    removed: list[str] = []
    for selector in NOISE_SELECTORS:
        for node in soup.select(selector):
            text = clean_text(node.get_text(" ", strip=True), 80)
            label = selector if not text else f"{selector}: {text}"
            removed.append(label)
            node.decompose()
    return removed


def _nearest_heading(node: Tag) -> str:
    heading = node.find(["h1", "h2", "h3", "h4"])
    if heading:
        return heading.get_text(" ", strip=True)
    previous = node.find_previous(["h1", "h2", "h3", "h4"])
    return previous.get_text(" ", strip=True) if previous else ""


def _links_from_node(node: Tag, base_url: str) -> list[ExtractedLink]:
    html = str(node)
    return extract_links(html, base_url)[:20]


def _signals(text: str, terms: list[str], url: str) -> list[str]:
    snippets: list[str] = []
    clean = clean_text(text, 50000)
    lower = clean.lower()
    for term in terms:
        pos = lower.find(term.lower())
        if pos < 0:
            continue
        start = max(0, pos - 120)
        end = min(len(clean), pos + 220)
        snippets.append(f"{url}: {clean[start:end]}")
    return _dedupe(snippets)[:12]


def _uncertainties(page: FetchedPage, blocks: list[PageBlock], links: list[DigestLink]) -> list[str]:
    items: list[str] = []
    lower_html = (page.html or "").lower()
    if page.status != "ok":
        items.append(f"fetch status is {page.status}")
    if len(page.text or "") < 500 and any(token in lower_html for token in ["__next", "app-root", "data-reactroot", "enable javascript"]):
        items.append("static HTML looks JS-heavy")
    if not blocks:
        items.append("no high-signal content block extracted")
    if not links and contains_any(page.text, ["インターン", "internship", "採用", "募集"]):
        items.append("recruiting text found but no candidate links extracted")
    return items


def _embedded_json_candidates(html: str) -> list[str]:
    soup = BeautifulSoup(html or "", "html.parser")
    payloads: list[str] = []
    for script in soup.find_all("script"):
        script_id = str(script.get("id") or "")
        script_type = str(script.get("type") or "")
        text = script.string or script.get_text("", strip=False)
        if not text:
            continue
        if script_type == "application/ld+json" or script_id in {"__NEXT_DATA__", "__NUXT_DATA__"}:
            payloads.append(clean_text(text, 1200))
            continue
        if any(token in text.lower() for token in ["intern", "job", "position", "recruit", "インターン", "採用"]):
            match = re.search(r"\{.*\}", text, flags=re.S)
            if match:
                payloads.append(clean_text(match.group(0), 1200))
    valid_payloads: list[str] = []
    for payload in payloads:
        try:
            json.loads(payload)
        except Exception:
            valid_payloads.append(payload)
        else:
            valid_payloads.append(payload)
    return valid_payloads


def _simple_selector(node: Tag, index: int) -> str:
    node_id = node.get("id")
    if node_id:
        return f"#{node_id}"
    classes = node.get("class") or []
    if classes:
        return f"{node.name}.{'.'.join(str(item) for item in classes[:2])}"
    return f"{node.name}:nth-of-type({index + 1})"


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for item in items:
        key = item.lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
    return unique
