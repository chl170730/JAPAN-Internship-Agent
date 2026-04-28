from __future__ import annotations

import re
from datetime import UTC, datetime

from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.decision import DecisionEngine
from app.core.fetcher import PageFetcher
from app.core.frontier import Frontier
from app.core.company_hints import company_hint_candidates
from app.core.models import (
    CrawlCandidate,
    EvidenceItem,
    ResolveOutcome,
    SearchOutcome,
    SourceCandidate,
)
from app.core.search import SearchClient, SearchUnavailable
from app.core.text_rules import CLOSED_TERMS, INTERNSHIP_TERMS, contains_any, has_japan_context
from app.core.url_rules import is_same_site_or_allowed, normalize_url


class InternshipSearchPipeline:
    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        decisions: DecisionEngine | None = None,
        search_client: SearchClient | None = None,
        fetcher: PageFetcher | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.decisions = decisions or DecisionEngine(self.settings)
        self.search_client = search_client or SearchClient(self.settings)
        self.fetcher = fetcher or PageFetcher(self.settings)

    async def resolve_company(self, company_query: str, force: bool = False) -> ResolveOutcome:
        company_query = company_query.strip()
        if not company_query:
            raise ValueError("company_query is required")
        confirmed = None if force else self.db.find_confirmed_source(company_query)
        if confirmed:
            return ResolveOutcome(
                company_query=company_query,
                canonical_company=str(confirmed["canonical_company"]),
                status="already_confirmed",
                confirmed_start_url=str(confirmed["start_url"]),
                candidates=[],
                notes=["Confirmed source cache hit."],
            )
        query_plan = await self.decisions.generate_queries(company_query)
        notes = list(self.decisions.notes)
        hinted_company, hinted_candidates = company_hint_candidates(company_query)
        try:
            search_results = await self.search_client.search_many(query_plan.queries)
        except SearchUnavailable as exc:
            search_results = []
            notes.append(f"Search failed: {exc}")
        candidates = await self.decisions.rank_search_results(company_query, search_results) if search_results else []
        candidates = _merge_source_candidates([*hinted_candidates, *candidates])
        notes = [*notes, *self.decisions.notes]
        if not candidates:
            outcome = ResolveOutcome(
                company_query=company_query,
                canonical_company=hinted_company or company_query,
                status="no_candidates",
                queries=query_plan.queries,
                notes=[*notes, "No official or mainstream recruiting URL candidates found."],
            )
            return self.db.save_resolution(outcome)
        canonical = hinted_company or _infer_canonical_company(company_query, candidates)
        outcome = ResolveOutcome(
            company_query=company_query,
            canonical_company=canonical,
            status="needs_confirmation",
            queries=query_plan.queries,
            candidates=candidates,
            notes=notes,
        )
        return self.db.save_resolution(outcome)

    async def confirm_and_crawl(self, session_id: int, candidate_index: int) -> tuple[int, SearchOutcome]:
        resolution = self.db.get_resolution(session_id)
        if not resolution:
            raise ValueError("resolution session not found")
        if candidate_index < 0 or candidate_index >= len(resolution.candidates):
            raise ValueError("candidate_index out of range")
        candidate = resolution.candidates[candidate_index]
        source_id = self.db.confirm_source(resolution.company_query, resolution.canonical_company, candidate)
        outcome = await self.search_company_jobs(resolution.canonical_company, candidate.url)
        self.db.save_outcome(source_id, outcome)
        return source_id, outcome

    async def crawl_source(self, source_id: int) -> SearchOutcome:
        source = self.db.get_source(source_id)
        if not source:
            raise ValueError("source not found")
        outcome = await self.search_company_jobs(str(source["canonical_company"]), str(source["start_url"]))
        self.db.save_outcome(source_id, outcome)
        return outcome

    async def collect_enabled_sources(self) -> dict[str, int]:
        counts = {"sources_checked": 0, "jobs_found": 0, "errors": 0}
        for source in self.db.list_sources(enabled_only=True):
            counts["sources_checked"] += 1
            try:
                outcome = await self.crawl_source(int(source["id"]))
                counts["jobs_found"] += len(outcome.jobs)
                if outcome.status == "error":
                    counts["errors"] += 1
            except Exception:
                counts["errors"] += 1
        return counts

    async def search_company_jobs(self, company: str, start_url: str) -> SearchOutcome:
        start_url = normalize_url(start_url)
        frontier = Frontier()
        frontier.push(
            CrawlCandidate(
                url=start_url,
                parent_url=None,
                link_text="confirmed start url",
                depth=0,
                priority=1.0,
                reason="User-confirmed start URL.",
            )
        )
        visited: set[str] = set()
        checked_urls: list[str] = []
        jobs = []
        evidence: list[EvidenceItem] = []
        errors: list[str] = []
        started_at = datetime.now(tz=UTC)

        while not frontier.empty() and len(visited) < self.settings.max_pages_per_company:
            if (datetime.now(tz=UTC) - started_at).total_seconds() > self.settings.max_seconds_per_company:
                errors.append(f"Stopped after {self.settings.max_seconds_per_company:.0f}s company crawl limit.")
                break
            candidate = frontier.pop()
            if not candidate:
                break
            normalized = normalize_url(candidate.url)
            if not normalized or normalized in visited:
                continue
            if candidate.depth > self.settings.max_depth:
                continue
            visited.add(normalized)
            checked_urls.append(normalized)
            page = await self.fetcher.fetch(normalized)
            if page.status in {"fetch_failed", "blocked", "login_required"}:
                evidence.append(EvidenceItem(url=normalized, text=page.error or page.status, kind=page.status))
                errors.append(f"{normalized}: {page.status}")
                continue

            classification = await self.decisions.classify_page(company, page)
            if classification.evidence_text:
                evidence.append(EvidenceItem(url=page.final_url, text=classification.evidence_text, kind=classification.page_type))

            if classification.recommended_action == "extract_jobs" or classification.page_type in {"job_detail", "job_list"}:
                extracted = await self.decisions.extract_jobs(company, page)
                for job in extracted:
                    if _is_valid_extracted_job(job, page.final_url, start_url):
                        jobs.append(job)
                    else:
                        errors.append(f"Rejected extracted job candidate from {page.final_url}: {job.title}")
                if extracted and classification.page_type == "job_detail":
                    continue

            if classification.page_type == "no_openings":
                continue
            if classification.page_type in {"login_required", "irrelevant"} and not classification.should_continue:
                continue
            if candidate.depth >= self.settings.max_depth:
                continue

            selected = await self.decisions.select_links(company, page, page.links)
            next_candidates = []
            for link in selected:
                url = normalize_url(link.url, page.final_url)
                if not url or url in visited:
                    continue
                if not is_same_site_or_allowed(url, start_url, self.settings.allowed_external_domains):
                    continue
                next_candidates.append(
                    CrawlCandidate(
                        url=url,
                        parent_url=page.final_url,
                        link_text="",
                        depth=candidate.depth + 1,
                        priority=link.score,
                        reason=link.reason,
                    )
                )
            frontier.extend(next_candidates)

        deduped_jobs = _dedupe_jobs(jobs)
        if deduped_jobs:
            status = "found_openings"
            confidence = max(job.confidence for job in deduped_jobs)
        elif _has_strong_no_opening_evidence(evidence) and not frontier.snapshot():
            status = "no_openings_found"
            confidence = 0.78
        elif checked_urls:
            status = "recruiting_page_found_but_no_specific_openings"
            confidence = 0.55
        else:
            status = "unknown"
            confidence = 0.35
        if datetime.now(tz=UTC) < started_at:
            errors.append("clock skew detected")
        return SearchOutcome(
            company=company,
            status=status,
            confirmed_start_url=start_url,
            checked_urls=checked_urls,
            jobs=deduped_jobs,
            evidence=evidence[:40],
            frontier=frontier.snapshot(),
            confidence=confidence,
            errors=[*errors, *self.decisions.notes],
        )


def pipeline_status(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    return {
        "name": "search-assisted-frontier-agent",
        "architecture": "Search API + human-confirmed source + bounded priority frontier + LLM structured decisions",
        "search_provider": settings.search_provider,
        "llm": {
            "base_url": settings.local_llm_base_url,
            "model": settings.local_llm_model,
            "required": settings.llm_required,
        },
        "stages": [
            "START",
            "RESOLVE_COMPANY_URL",
            "WAIT_USER_CONFIRMATION",
            "CRAWL_PAGE",
            "CLASSIFY_PAGE",
            "EXTRACT_LINKS",
            "SELECT_NEXT_LINKS",
            "VISIT_NEXT_LINK",
            "EXTRACT_JOB_INFO",
            "SAVE_TO_DB",
            "DONE",
        ],
        "limits": {
            "max_depth": settings.max_depth,
            "max_pages_per_company": settings.max_pages_per_company,
            "max_links_per_page": settings.max_links_per_page,
            "min_link_score": settings.min_link_score,
            "max_seconds_per_company": settings.max_seconds_per_company,
        },
    }


def _infer_canonical_company(company_query: str, candidates: list[SourceCandidate]) -> str:
    best = candidates[0]
    combined = f"{best.title} {best.snippet}"
    escaped = re.escape(company_query)
    alias_match = re.search(rf"([A-Za-z0-9\u3040-\u30ff\u3400-\u9fff・ー株式会社合同会社 ]{{2,80}})[（(]\s*{escaped}\s*[)）]", combined, flags=re.I)
    if alias_match:
        name = alias_match.group(1).strip(" -|｜")
        if name and name.lower() != company_query.lower():
            return f"{name} ({company_query.upper()})" if company_query.isascii() else name
    title = best.title.strip()
    if title:
        for sep in ["|", "｜", "-", "–", "採用", "Careers", "careers"]:
            if sep in title:
                head = title.split(sep)[0].strip()
                if 2 <= len(head) <= 80 and not _is_generic_company_head(head):
                    return head
        if 2 <= len(title) <= 80 and not _is_generic_company_head(title):
            return title
    return company_query


def _merge_source_candidates(candidates: list[SourceCandidate]) -> list[SourceCandidate]:
    merged: dict[str, SourceCandidate] = {}
    for candidate in candidates:
        key = candidate.url.rstrip("/")
        current = merged.get(key)
        if current is None or candidate.confidence > current.confidence:
            merged[key] = candidate
    return sorted(merged.values(), key=lambda item: item.confidence, reverse=True)


def _is_generic_company_head(value: str) -> bool:
    generic = {"career", "careers", "採用情報", "採用", "jobs", "recruit", "recruiting"}
    return value.strip().lower() in generic


def _is_valid_extracted_job(job, page_url: str = "", start_url: str = "") -> bool:
    text = f"{job.title} {job.location} {job.summary} {job.skills_requirements} {job.evidence_text}".lower()
    if not contains_any(text, INTERNSHIP_TERMS):
        return False
    if not has_japan_context(text, [job.source_url, job.apply_url, page_url, start_url]):
        return False
    return job.category in {"SE", "MLE", "Agent"}


def _dedupe_jobs(jobs):
    seen: set[str] = set()
    unique = []
    for job in jobs:
        key = (job.apply_url or job.source_url or f"{job.company}|{job.title}|{job.location}").lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(job)
    return unique


def _has_strong_no_opening_evidence(evidence: list[EvidenceItem]) -> bool:
    return any(item.kind == "no_openings" or contains_any(item.text, CLOSED_TERMS) for item in evidence)
