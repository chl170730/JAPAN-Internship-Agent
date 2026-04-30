from __future__ import annotations

from dataclasses import dataclass

from app.core.models import FetchedPage, JobOpening
from app.core.text_rules import (
    AGENT_TERMS,
    CLOSED_TERMS,
    INTERNSHIP_TERMS,
    MLE_TERMS,
    OPEN_TERMS,
    SE_TERMS,
    contains_any,
    has_japan_context,
)


@dataclass(frozen=True)
class VerificationResult:
    accepted: bool
    job: JobOpening
    reasons: list[str]


class EvidenceVerifier:
    """Deterministic guardrail between extraction and persistence.

    The extractor may be LLM-backed or rule-backed. This verifier keeps the
    database grounded in observable evidence before a candidate can be saved.
    """

    target_categories = {"SE", "MLE", "Agent"}

    def verify(self, job: JobOpening, page: FetchedPage, start_url: str = "") -> VerificationResult:
        reasons: list[str] = []
        job = self._normalize(job, page)
        title_text = job.title.strip()
        text = " ".join(
            [
                job.title,
                job.location,
                job.summary,
                job.skills_requirements,
                job.evidence_text,
                page.title,
                page.final_url,
            ]
        )
        urls = [job.source_url, job.apply_url, page.final_url, start_url]

        if not title_text:
            reasons.append("missing title")
        if _looks_like_broken_page(text):
            reasons.append("page is not a valid public opening page")
        if _is_generic_or_non_role_title(title_text):
            reasons.append("title is too generic or not a role/program title")
        if _looks_like_content_or_advice_page(title_text, text, urls):
            reasons.append("content/advice/interview page is not a job opening")
        if _looks_business_only_program_title(title_text):
            reasons.append("business/consulting program is outside SE/MLE/Agent scope")
        if not _has_role_or_program_title_signal(title_text):
            reasons.append("title does not identify a technical internship role or program")
        if not contains_any(text, INTERNSHIP_TERMS):
            reasons.append("no internship evidence")
        if not has_japan_context(text, urls):
            reasons.append("no Japan location/team evidence")
        if job.category not in self.target_categories:
            reasons.append(f"category {job.category or 'unknown'} is not SE/MLE/Agent")
        if job.status == "closed":
            reasons.append("job status is closed")
        if _has_closed_signal_without_open_signal(text):
            reasons.append("closed/expired signal without a competing open/apply signal")
        if not _has_opening_page_evidence(text, urls):
            reasons.append("no application, deadline, requirement, or program-detail evidence")
        if job.status == "unknown" and not _has_strong_apply_or_deadline_signal(text):
            reasons.append("unknown status without strong apply/deadline evidence")
        if job.confidence < 0.25:
            reasons.append("confidence below minimum evidence threshold")

        if reasons:
            return VerificationResult(accepted=False, job=job, reasons=reasons)
        return VerificationResult(
            accepted=True,
            job=job,
            reasons=["accepted: target Japan internship with sufficient evidence"],
        )

    def _normalize(self, job: JobOpening, page: FetchedPage) -> JobOpening:
        if not job.source_url:
            job.source_url = page.final_url
        if not job.apply_url:
            job.apply_url = job.source_url
        if not job.evidence_text:
            job.evidence_text = page.text[:800]
        return job


def _has_closed_signal_without_open_signal(text: str) -> bool:
    return contains_any(text, CLOSED_TERMS) and not contains_any(text, OPEN_TERMS)


def _looks_like_broken_page(text: str) -> bool:
    broken_terms = [
        "not found",
        "page not found",
        "404",
        "お探しのページは見つかりません",
        "ページが見つかりません",
    ]
    return contains_any(text[:1200], broken_terms)


def _is_generic_or_non_role_title(title: str) -> bool:
    normalized = title.strip().lower()
    generic_titles = {
        "job categories",
        "students & new graduates",
        "new graduates",
        "new graduate recruiting",
        "internship 2026",
        "internship2026",
        "インターンシップ2026",
        "インターンシップについて",
        "採用情報",
        "新卒採用",
        "not found",
    }
    if normalized in generic_titles:
        return True
    return contains_any(title, ["採用担当者の本音", "就活アドバイス", "社員紹介", "社員インタビュー"])


def _looks_like_content_or_advice_page(title: str, text: str, urls: list[str]) -> bool:
    url_text = " ".join(urls).lower()
    title_and_url = f"{title} {url_text}"
    content_markers = [
        "採用担当者の本音",
        "就活",
        "就職活動",
        "アドバイス",
        "社員紹介",
        "社員インタビュー",
        "インタビュー",
        "座談会",
        "対談",
        "コラム",
        "ブログ",
        "blog",
        "column",
        "interview",
        "/topics/",
        "/feature/",
        "/people/",
        "/special/",
        "people_culture",
    ]
    if contains_any(title_and_url, content_markers):
        return True
    seminar_markers = ["セミナー", "説明会", "seminar"]
    if contains_any(title, seminar_markers) and not contains_any(text[:2500], ["募集要項", "応募資格", "course name", "job description", "jd code"]):
        return True
    return False


def _looks_business_only_program_title(title: str) -> bool:
    business_terms = [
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
    ]
    technical_terms = [
        "it",
        "itソリューション",
        "dx",
        "security",
        "セキュリティ",
        "engineer",
        "エンジニア",
        "software",
        "machine learning",
        "データ",
        "ai",
        "tech camp",
        "夏の陣",
        "r&d",
        "研究開発",
    ]
    return contains_any(title, business_terms) and not contains_any(title, technical_terms)


def _has_role_or_program_title_signal(title: str) -> bool:
    if contains_any(title, SE_TERMS + MLE_TERMS + AGENT_TERMS):
        return True
    role_title_terms = [
        "internship",
        "intern",
        "インターンシップ",
        "インターン",
        "コース",
        "course",
        "program",
        "プログラム",
        "camp",
        "ハッカソン",
        "hackathon",
        "夏の陣",
        "tech camp",
        "r&d",
        "研究開発",
        "security",
        "セキュリティ",
        "dx",
        "it",
        "swe",
    ]
    return contains_any(title, role_title_terms)


def _has_opening_page_evidence(text: str, urls: list[str]) -> bool:
    url_text = " ".join(urls).lower()
    opening_terms = [
        "apply now",
        "apply",
        "entry",
        "エントリー",
        "応募",
        "応募受付期間",
        "募集期間",
        "募集要項",
        "応募資格",
        "対象",
        "deadline",
        "締切",
        "requirements",
        "job description",
        "course name",
        "jd code",
        "開催期間",
        "開催コース",
        "開催プログラム",
        "選考プロセス",
        "時給",
        "勤務地",
        "拠点",
    ]
    detail_url_terms = [
        "/internship/",
        "/internships/",
        "/graduates/event/",
        "/graduates/internship/",
        "/detail/",
        "/jobs/",
        "/job/",
    ]
    return contains_any(text, opening_terms) or any(term in url_text for term in detail_url_terms)


def _has_strong_apply_or_deadline_signal(text: str) -> bool:
    return contains_any(text, ["apply now", "応募受付期間", "募集期間", "deadline", "締切", "エントリー", "応募"])
