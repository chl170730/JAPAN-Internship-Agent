from __future__ import annotations

from app.core.db import Database
from app.core.models import FetchedPage, JobOpening
from app.core.verifier import EvidenceVerifier


def audit_existing_jobs(db: Database, prune: bool = False) -> dict[str, object]:
    verifier = EvidenceVerifier()
    jobs = db.list_jobs()
    rejected: list[dict[str, object]] = []
    accepted = 0

    for row in jobs:
        job = _job_from_row(row)
        page = FetchedPage(
            url=job.source_url,
            final_url=job.source_url,
            title=job.title,
            text=job.evidence_text,
        )
        result = verifier.verify(job, page, str(row.get("source_url") or ""))
        if result.accepted:
            accepted += 1
            continue
        rejected.append({"id": row["id"], "company": row["company"], "title": row["title"], "reasons": result.reasons})
        if prune:
            db.delete_job(int(row["id"]))

    return {
        "checked": len(jobs),
        "accepted": accepted,
        "rejected": len(rejected),
        "pruned": len(rejected) if prune else 0,
        "rejected_jobs": rejected,
    }


def _job_from_row(row: dict[str, object]) -> JobOpening:
    return JobOpening(
        company=str(row.get("company") or ""),
        title=str(row.get("title") or ""),
        location=str(row.get("location") or ""),
        category=str(row.get("category") or "Other"),
        tags=list(row.get("tags") or []),
        status=str(row.get("status") or "unknown"),
        source_url=str(row.get("source_url") or ""),
        apply_url=str(row.get("apply_url") or ""),
        summary=str(row.get("summary") or ""),
        skills_requirements=str(row.get("skills_requirements") or ""),
        deadline=str(row.get("deadline") or ""),
        evidence_text=str(row.get("evidence_text") or ""),
        confidence=float(row.get("confidence") or 0.0),
    )
