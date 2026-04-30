from __future__ import annotations

import re


JAPAN_TERMS = [
    "japan",
    "tokyo",
    "日本",
    "東京",
    "nihombashi",
    "yokohama",
    "osaka",
    "kyoto",
    "fukuoka",
    "jpn",
]
INTERNSHIP_TERMS = ["intern", "internship", "インターン", "インターンシップ", "就業体験", "summer program"]
SE_TERMS = [
    "software engineer",
    "swe",
    "backend",
    "frontend",
    "front-end",
    "full stack",
    "platform",
    "infra",
    "engineer",
    "エンジニア",
    "ソフトウェア",
    "技術職",
    "itソリューション",
    "it solution",
    "システム",
    "アプリケーション",
    "プロダクト開発",
    "セキュリティ",
    "dx",
]
MLE_TERMS = [
    "machine learning",
    "ml engineer",
    "applied scientist",
    "data scientist",
    "deep learning",
    "機械学習",
    "ai engineer",
    "データサイエンス",
    "データサイエンティスト",
    "人工知能",
]
AGENT_TERMS = [
    "ai agent",
    "agentic",
    "llm app",
    "llm application",
    "rag",
    "tool use",
    "tool-use",
    "workflow orchestration",
    "autonomous workflow",
    "エージェント",
]
OPEN_TERMS = ["apply", "応募", "エントリー", "entry", "submit application", "募集", "受付中", "募集中"]
CLOSED_TERMS = [
    "closed",
    "expired",
    "no longer accepting",
    "募集終了",
    "受付終了",
    "現在募集はありません",
    "応募受付を終了",
]
LOGIN_TERMS = ["login required", "sign in", "ログイン", "会員登録", "authentication required"]


def clean_text(text: str, max_chars: int = 12000) -> str:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    return cleaned[:max_chars]


def contains_any(text: str, terms: list[str]) -> bool:
    lower = (text or "").lower()
    return any(term.lower() in lower for term in terms)


def has_japanese_text(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff\u3400-\u9fff]", text or ""))


def has_japan_context(text: str, urls: list[str] | None = None) -> bool:
    if contains_any(text, JAPAN_TERMS):
        return True
    url_text = " ".join(urls or []).lower()
    if any(token in url_text for token in [".co.jp", ".ac.jp", ".go.jp", ".or.jp", "/jp/", "japan", "tokyo", "jpn"]):
        return True
    return has_japanese_text(text) and ".jp" in url_text


def classify_category(text: str) -> tuple[str, list[str]]:
    lower = (text or "").lower()
    tags: list[str] = []
    if contains_any(lower, AGENT_TERMS):
        tags.append("Agent")
    if contains_any(lower, MLE_TERMS):
        tags.append("MLE")
    if contains_any(lower, SE_TERMS):
        tags.append("SE")
    if "Agent" in tags:
        return "Agent", tags
    if "MLE" in tags:
        return "MLE", tags
    if "SE" in tags:
        return "SE", tags
    return "Other", tags


def infer_open_status(text: str) -> tuple[str, str]:
    has_closed = contains_any(text, CLOSED_TERMS)
    has_strong_open = contains_any(
        text,
        [
            "apply now",
            "entry",
            "エントリー",
            "エントリーはこちら",
            "応募受付中",
            "受付中",
            "募集中",
            "募集期間",
            "応募受付期間",
        ],
    )
    if has_closed and not has_strong_open:
        return "closed", "closed signal found on page"
    if has_strong_open or contains_any(text, OPEN_TERMS):
        return "open", "apply/recruiting signal found on page"
    return "unknown", "no strong open or closed signal"


def is_target_job_text(text: str, urls: list[str] | None = None) -> bool:
    return contains_any(text, INTERNSHIP_TERMS) and has_japan_context(text, urls) and (
        contains_any(text, SE_TERMS) or contains_any(text, MLE_TERMS) or contains_any(text, AGENT_TERMS)
    )


def has_strong_internship_context(title: str, url: str, text: str) -> bool:
    title_url = f"{title} {url}"
    if contains_any(title_url, INTERNSHIP_TERMS):
        return True
    if contains_any(title_url, ["people_culture", "woman", "interview", "special/people", "社員紹介", "社風", "culture"]):
        return False
    return contains_any((text or "")[:1200], INTERNSHIP_TERMS)
