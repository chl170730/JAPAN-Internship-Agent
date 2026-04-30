from __future__ import annotations

from dataclasses import dataclass

from app.core.models import DigestLink, PageDigest
from app.core.text_rules import (
    AGENT_TERMS,
    CLOSED_TERMS,
    INTERNSHIP_TERMS,
    JAPAN_TERMS,
    MLE_TERMS,
    OPEN_TERMS,
    SE_TERMS,
    contains_any,
)


TECH_TERMS = SE_TERMS + MLE_TERMS + AGENT_TERMS
DETAIL_TERMS = [
    "詳細",
    "detail",
    "view more",
    "募集要項",
    "開催概要",
    "開催コース",
    "開催プログラム",
    "program",
    "course",
    "entry",
    "エントリー",
]
NOISE_TERMS = [
    "investor relations",
    "/ir/",
    "investor",
    "privacy",
    "cookie",
    "terms",
    "sustainability",
    "security policy",
    "news",
    "press",
    "blog",
    "column",
    "interview",
    "社員インタビュー",
    "社員紹介",
    "採用担当者の本音",
    "就活",
    "faq",
    "動画ギャラリー",
    "technology-video-gallery",
    "福利厚生",
    "culture",
]
GENERIC_NAV_TERMS = ["採用情報", "careers", "職種紹介", "メッセージ", "会社情報", "企業情報"]
TECH_STRONG_TERMS = [
    "it solution",
    "itソリューション",
    "dx expert",
    "dxエキスパート",
    "security",
    "セキュリティ",
    "engineer",
    "エンジニア",
    "software",
    "machine learning",
    "ai engineer",
    "r&d",
    "研究開発",
    "tech camp",
    "夏の陣",
]
BUSINESS_ONLY_TERMS = [
    "consulting",
    "コンサルティング",
    "経営戦略",
    "business",
    "ビジネス",
    "sales",
    "営業",
    "marketing",
    "マーケティング",
    "総合職",
    "事務",
]
OPEN_POSITION_TERMS = [
    "open positions",
    "job openings",
    "jobs?",
    "employment_type=internship",
    "employment_type=internships",
    "募集職種",
    "求人一覧",
]


@dataclass(frozen=True)
class ScoreResult:
    score: float
    reasons: list[str]
    noise: bool = False


class EvidenceScorer:
    def score_text(self, text: str, url: str = "") -> ScoreResult:
        haystack = f"{text} {url}"
        score = 0.0
        reasons: list[str] = []
        if contains_any(haystack, INTERNSHIP_TERMS):
            score += 0.35
            reasons.append("internship signal")
        if contains_any(haystack, TECH_TERMS):
            score += 0.25
            reasons.append("technical role signal")
        if contains_any(haystack, OPEN_TERMS):
            score += 0.2
            reasons.append("open/apply signal")
        if contains_any(haystack, DETAIL_TERMS):
            score += 0.15
            reasons.append("detail/program signal")
        if contains_any(haystack, JAPAN_TERMS) or ".jp" in (url or "").lower():
            score += 0.1
            reasons.append("Japan signal")
        if contains_any(haystack, ["2027卒", "2028卒", "2029卒", "2027年", "2028年", "2029年"]):
            score += 0.15
            reasons.append("cohort/year signal")
        if contains_any(haystack, CLOSED_TERMS):
            score -= 0.25
            reasons.append("closed signal")
        noise = contains_any(haystack, NOISE_TERMS)
        if noise:
            score -= 0.35
            reasons.append("noise signal")
        if contains_any(text, GENERIC_NAV_TERMS) and len(text) < 120:
            score -= 0.2
            reasons.append("generic navigation")
        return ScoreResult(score=max(0.0, min(score, 0.98)), reasons=reasons, noise=noise)

    def score_link(self, link: DigestLink | str, text: str = "", context: str = "") -> ScoreResult:
        if isinstance(link, DigestLink):
            haystack = f"{link.url} {link.text} {link.context}"
            url = link.url
        else:
            haystack = f"{link} {text} {context}"
            url = link
        result = self.score_text(haystack, url)
        score = result.score
        reasons = list(result.reasons)
        lower_url = (url or "").lower()
        link_text = text or (link.text if isinstance(link, DigestLink) else "")
        link_haystack = f"{link_text} {url}"
        if contains_any(link_haystack, TECH_STRONG_TERMS):
            score += 0.25
            reasons.append("strong technical detail signal")
        if contains_any(link_haystack, OPEN_POSITION_TERMS):
            score += 0.35
            reasons.append("open positions/list signal")
        if any(token in lower_url for token in ["/event/", "/internship/", "/contents/internship/", "/jobs/", "/job/"]):
            score += 0.2
            reasons.append("detail-like URL")
        if contains_any(link_haystack, BUSINESS_ONLY_TERMS) and not contains_any(link_haystack, TECH_STRONG_TERMS):
            score -= 0.55
            reasons.append("business-only/non-technical program signal")
        if any(token in lower_url for token in ["/interview/", "/news/", "/topics/", "/feature/", "/sustainability/", "technology-video-gallery"]):
            score -= 0.3
            reasons.append("low-value URL pattern")
        return ScoreResult(score=max(0.0, min(score, 0.98)), reasons=reasons, noise=result.noise)

    def audit_digest(self, digest: PageDigest) -> dict[str, object]:
        high_blocks = [block for block in digest.high_signal_blocks if block.score >= 0.55 and not block.noise]
        high_links = [link for link in digest.candidate_links if link.score >= 0.55 and link.accepted]
        has_open = bool(digest.open_signals)
        has_closed = bool(digest.closed_signals)
        if has_closed and not has_open and not high_links:
            status = "strong_no_opening"
        elif high_blocks or high_links or has_open:
            status = "promising"
        elif digest.uncertainties:
            status = "uncertain"
        else:
            status = "low_value"
        return {
            "status": status,
            "block_count": len(digest.high_signal_blocks),
            "high_block_count": len(high_blocks),
            "high_link_count": len(high_links),
            "has_open_signal": has_open,
            "has_closed_signal": has_closed,
        }
