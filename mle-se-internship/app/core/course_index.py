from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

from app.core.models import FetchedPage, JobCandidateTrace, JobOpening
from app.core.text_rules import clean_text, contains_any, infer_open_status
from app.core.url_rules import normalize_url


@dataclass(frozen=True)
class CourseDefinition:
    title: str
    aliases: tuple[str, ...]
    slug: str
    category: str
    tags: tuple[str, ...]
    technical: bool = True


@dataclass
class CourseIndexResult:
    jobs: list[JobOpening] = field(default_factory=list)
    rejected: list[JobCandidateTrace] = field(default_factory=list)
    used: bool = False
    notes: list[str] = field(default_factory=list)


COURSES = [
    CourseDefinition(
        title="経営戦略コンサルティングコース",
        aliases=("経営戦略コンサルティング", "CONSULTING"),
        slug="consulting",
        category="Other",
        tags=("Other",),
        technical=False,
    ),
    CourseDefinition(
        title="ITソリューションコース",
        aliases=("ITソリューション", "IT SOLUTION"),
        slug="it",
        category="SE",
        tags=("SE",),
    ),
    CourseDefinition(
        title="DXエキスパートコース",
        aliases=("DXエキスパート", "DX EXPERT"),
        slug="dx",
        category="MLE",
        tags=("MLE", "SE"),
    ),
    CourseDefinition(
        title="セキュリティコース",
        aliases=("セキュリティ", "SECURITY"),
        slug="security",
        category="SE",
        tags=("SE",),
    ),
]


class CourseIndexExtractor:
    def extract(self, company: str, page: FetchedPage) -> CourseIndexResult:
        if not _looks_like_course_index(page):
            return CourseIndexResult(notes=["course_index_fallback_skipped: page does not look like an internship course index"])

        result = CourseIndexResult(used=True)
        text = page.text or ""
        for course in COURSES:
            index = _find_course_index(text, course)
            if index < 0:
                continue
            evidence = _course_evidence(text, index)
            source_url = _course_source_url(page.final_url, course.slug)
            if not course.technical:
                result.rejected.append(
                    JobCandidateTrace(
                        source_url=source_url or page.final_url,
                        title=course.title,
                        category=course.category,
                        status="unknown",
                        accepted=False,
                        rejection_reasons=["non-technical consulting course"],
                        evidence_text=evidence,
                        confidence=0.0,
                    )
                )
                continue

            status, reason = infer_open_status(evidence)
            result.jobs.append(
                JobOpening(
                    company=company,
                    title=course.title,
                    location=_infer_location(evidence),
                    category=course.category,
                    tags=list(course.tags),
                    status=status,
                    source_url=source_url or page.final_url,
                    apply_url=source_url or page.final_url,
                    summary=f"Detected from internship course index fallback. Status: {reason}.",
                    skills_requirements=_infer_skills(evidence),
                    evidence_text=evidence,
                    confidence=0.45 if status == "unknown" else 0.52,
                )
            )

        if result.jobs:
            result.notes.append(f"course_index_fallback_used: extracted {len(result.jobs)} technical course candidate(s)")
        elif result.rejected:
            result.notes.append("course_index_fallback_used: only non-technical course candidates found")
        else:
            result.notes.append("course_index_fallback_used: no known technical course block found")
        return result


def _looks_like_course_index(page: FetchedPage) -> bool:
    haystack = f"{page.title} {page.final_url} {page.text}"
    url_lower = (page.final_url or "").lower()
    is_cohort_index_url = bool(re.search(r"/recruit/\d{4}/?$", url_lower)) or bool(re.search(r"/recruit/\d{4}/contents/internship/?$", url_lower))
    if not is_cohort_index_url:
        return False
    return contains_any(haystack, ["2028年卒", "2028卒", "インターンシップ情報", "応募受付", "VIEW MORE", "コース"])


def _find_course_index(text: str, course: CourseDefinition) -> int:
    title_index = text.find(course.title)
    if title_index >= 0:
        return title_index
    matches = [text.find(alias) for alias in course.aliases if text.find(alias) >= 0]
    return min(matches) if matches else -1


def _course_evidence(text: str, index: int) -> str:
    start = max(0, index - 120)
    snippet = text[start : index + 1900]
    if "インターンシップ" not in snippet and "インターン" in text[:1200]:
        snippet = f"{text[:500]} {snippet}"
    return clean_text(snippet, 1200)


def _course_source_url(final_url: str, slug: str) -> str:
    normalized = normalize_url(final_url)
    if not normalized:
        return ""
    if "/contents/internship/" in normalized:
        base = normalized.split("/contents/internship/", 1)[0] + "/contents/internship/"
    else:
        base = normalized.rstrip("/") + "/contents/internship/"
    return normalize_url(urljoin(base, f"{slug}/"))


def _infer_location(text: str) -> str:
    if "横浜" in text:
        return "Tokyo / Yokohama, Japan" if "東京" in text else "Yokohama, Japan"
    if "東京" in text or "大手町" in text:
        return "Tokyo, Japan"
    return "Japan"


def _infer_skills(text: str) -> str:
    skills = []
    for token in ["IT", "DX", "AI", "データサイエンス", "セキュリティ", "プログラミング", "システム開発"]:
        if token.lower() in text.lower():
            skills.append(token)
    return ", ".join(skills)
