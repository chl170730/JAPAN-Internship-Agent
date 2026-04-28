from __future__ import annotations

from dataclasses import dataclass

from app.core.models import FetchedPage, JobOpening
from app.core.text_rules import (
    CLOSED_TERMS,
    INTERNSHIP_TERMS,
    OPEN_TERMS,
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

        if not job.title.strip():
            reasons.append("missing title")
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
