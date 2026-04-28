from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from app.core.config import ALLOWED_EXTERNAL_ATS_DOMAINS, OFFICIAL_HINTS


BLOCKED_DOMAINS = {
    "glassdoor.com",
    "indeed.com",
    "jp.indeed.com",
    "reddit.com",
    "medium.com",
    "qiita.com",
    "zenn.dev",
    "note.com",
    "blogspot.com",
}


TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "fbclid", "gclid"}


def normalize_url(url: str, base_url: str = "") -> str:
    if not url:
        return ""
    absolute = urljoin(base_url, url.strip())
    parsed = urlparse(absolute)
    if parsed.scheme not in {"http", "https"}:
        return ""
    query = urlencode([(key, value) for key, value in parse_qsl(parsed.query) if key not in TRACKING_PARAMS])
    return urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path or "/", "", query, ""))


def host(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")


def root_domain(hostname: str) -> str:
    parts = hostname.lower().removeprefix("www.").split(".")
    if len(parts) <= 2:
        return ".".join(parts)
    if parts[-2] in {"co", "ac", "go", "or", "ne"} and parts[-1] == "jp" and len(parts) >= 3:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def is_blocked_domain(url: str) -> bool:
    hostname = host(url)
    return any(hostname == blocked or hostname.endswith(f".{blocked}") for blocked in BLOCKED_DOMAINS)


def is_allowed_external(url: str, allowed_domains: list[str] | None = None) -> bool:
    hostname = host(url)
    allowed = allowed_domains or ALLOWED_EXTERNAL_ATS_DOMAINS
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in allowed)


def is_same_site_or_allowed(url: str, start_url: str, allowed_domains: list[str] | None = None) -> bool:
    if is_blocked_domain(url):
        return False
    url_host = host(url)
    start_host = host(start_url)
    if not url_host or not start_host:
        return False
    if url_host == start_host:
        return True
    if root_domain(url_host) == root_domain(start_host):
        return True
    return is_allowed_external(url, allowed_domains)


def looks_like_recruiting_url(url: str, title: str = "", snippet: str = "") -> bool:
    haystack = f"{url} {title} {snippet}".lower()
    return any(hint.lower() in haystack for hint in OFFICIAL_HINTS)


def looks_like_job_board_noise(url: str, title: str = "", snippet: str = "") -> bool:
    if is_blocked_domain(url):
        return True
    haystack = f"{url} {title} {snippet}".lower()
    noise = ["salary", "review", "interview questions", "口コミ", "評判", "news", "press release"]
    return any(token in haystack for token in noise)
