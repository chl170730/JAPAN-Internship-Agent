from __future__ import annotations

import re
from datetime import UTC, datetime

from app.core.config import Settings, get_settings
from app.core.course_index import CourseIndexExtractor
from app.core.db import Database
from app.core.decision import DecisionEngine
from app.core.digest import PageDigestBuilder
from app.core.fetcher import PageFetcher
from app.core.frontier import Frontier
from app.core.company_hints import company_hint_candidates
from app.core.models import (
    CrawlCandidate,
    DigestTrace,
    EvidenceItem,
    FetchedPage,
    FrontierEventTrace,
    JobCandidateTrace,
    LinkDecisionTrace,
    PageVisitTrace,
    PageDigest,
    RetryAttemptTrace,
    ResolveOutcome,
    RunDebugReport,
    SearchOutcome,
    SourceCandidate,
)
from app.core.search import SearchClient, SearchUnavailable
from app.core.scorer import EvidenceScorer
from app.core.text_rules import CLOSED_TERMS, OPEN_TERMS, contains_any
from app.core.url_rules import host, is_blocked_domain, is_same_site_or_allowed, normalize_url
from app.core.verifier import EvidenceVerifier


class InternshipSearchPipeline:
    def __init__(
        self,
        db: Database,
        settings: Settings | None = None,
        decisions: DecisionEngine | None = None,
        search_client: SearchClient | None = None,
        fetcher: PageFetcher | None = None,
        verifier: EvidenceVerifier | None = None,
        course_extractor: CourseIndexExtractor | None = None,
        digest_builder: PageDigestBuilder | None = None,
        scorer: EvidenceScorer | None = None,
    ) -> None:
        self.db = db
        self.settings = settings or get_settings()
        self.decisions = decisions or DecisionEngine(self.settings)
        self.search_client = search_client or SearchClient(self.settings)
        self.fetcher = fetcher or PageFetcher(self.settings)
        self.verifier = verifier or EvidenceVerifier()
        self.course_extractor = course_extractor or CourseIndexExtractor()
        self.scorer = scorer or EvidenceScorer()
        self.digest_builder = digest_builder or PageDigestBuilder(self.settings, self.scorer)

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
        start_candidates, startup_notes = _expanded_start_candidates(start_url)
        frontier.extend(start_candidates)
        visited: set[str] = set()
        checked_urls: list[str] = []
        jobs = []
        evidence: list[EvidenceItem] = []
        errors: list[str] = []
        page_visits: list[PageVisitTrace] = []
        link_decisions: list[LinkDecisionTrace] = []
        job_candidates: list[JobCandidateTrace] = []
        digest_traces: list[DigestTrace] = []
        frontier_events: list[FrontierEventTrace] = []
        retry_attempts: list[RetryAttemptTrace] = []
        verifier_notes: list[str] = [*startup_notes, _decision_model_note(self.settings)]
        started_at = datetime.now(tz=UTC)
        termination_reason = ""

        while not frontier.empty() and len(visited) < self.settings.max_pages_per_company:
            if (datetime.now(tz=UTC) - started_at).total_seconds() > self.settings.max_seconds_per_company:
                errors.append(f"Stopped after {self.settings.max_seconds_per_company:.0f}s company crawl limit.")
                termination_reason = "technical stop: max seconds reached"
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
                page_visits.append(_page_visit_trace(candidate, page))
                evidence.append(EvidenceItem(url=normalized, text=page.error or page.status, kind=page.status))
                errors.append(f"{normalized}: {page.status}")
                continue

            digest = self.digest_builder.build(page)
            digest_traces.append(_digest_trace(digest))
            early_audit = self.scorer.audit_digest(digest)
            verifier_notes.append(f"early_audit {page.final_url}: {early_audit}")

            classification = await self.decisions.classify_digest(company, page, digest)
            page_visits.append(_page_visit_trace(candidate, page, classification))
            if classification.evidence_text:
                evidence.append(EvidenceItem(url=page.final_url, text=classification.evidence_text, kind=classification.page_type))
            for signal in digest.open_signals:
                evidence.append(EvidenceItem(url=page.final_url, text=signal, kind="open_signal"))
            for signal in digest.closed_signals:
                evidence.append(EvidenceItem(url=page.final_url, text=signal, kind="closed_signal"))

            if _should_try_extract_jobs(classification, page):
                extracted = await self.decisions.extract_jobs_from_digest(company, page, digest)
                accepted_from_page = False
                for job in extracted:
                    verification = self.verifier.verify(job, page, start_url)
                    job_candidates.append(
                        JobCandidateTrace(
                            source_url=verification.job.source_url or page.final_url,
                            title=verification.job.title,
                            category=verification.job.category,
                            status=verification.job.status,
                            accepted=verification.accepted,
                            rejection_reasons=verification.reasons,
                            evidence_text=verification.job.evidence_text,
                            confidence=verification.job.confidence,
                        )
                    )
                    verifier_notes.extend(verification.reasons)
                    if verification.accepted:
                        jobs.append(verification.job)
                        accepted_from_page = True
                    else:
                        errors.append(f"Rejected extracted job candidate from {page.final_url}: {job.title} ({'; '.join(verification.reasons)})")
                if accepted_from_page and classification.page_type == "job_detail":
                    continue

            if classification.page_type == "no_openings":
                continue
            if classification.page_type in {"login_required", "irrelevant"} and not classification.should_continue:
                continue
            if candidate.depth >= self.settings.max_depth:
                continue

            if _should_bypass_llm_link_selection_for_recovery(classification, page, digest):
                selected = []
                verifier_notes.append(f"self_recovery_bypassed_llm_link_selection: {page.final_url}")
            else:
                selected = await self.decisions.select_digest_links(company, page, digest)
            selected_urls: set[str] = set()
            next_candidates = []
            for link in selected:
                url = normalize_url(link.url, page.final_url)
                selected_urls.add(url or link.url)
                link_text = _link_text_for_url(page, url or link.url) or _digest_link_text(digest, url or link.url)
                accepted = True
                rejection_reason = ""
                if not url:
                    accepted = False
                    rejection_reason = "invalid URL"
                elif url in visited:
                    accepted = False
                    rejection_reason = "already visited"
                elif not _is_allowed_next_url(url, start_url, page.final_url, link_text, company, self.settings.allowed_external_domains):
                    accepted = False
                    rejection_reason = "outside confirmed site or allowed ATS domains"
                link_decisions.append(
                    LinkDecisionTrace(
                        from_url=page.final_url,
                        to_url=url or link.url,
                        link_text=link_text,
                        score=link.score,
                        accepted=accepted,
                        reason=rejection_reason or link.reason,
                        depth=candidate.depth + 1,
                    )
                )
                if not accepted:
                    frontier_events.append(
                        FrontierEventTrace(
                            from_url=page.final_url,
                            to_url=url or link.url,
                            link_text=link_text,
                            priority=link.score,
                            accepted=False,
                            reason=rejection_reason,
                            event_type="rejected",
                            depth=candidate.depth + 1,
                        )
                    )
                    continue
                frontier_events.append(
                    FrontierEventTrace(
                        from_url=page.final_url,
                        to_url=url,
                        link_text=link_text,
                        priority=link.score,
                        accepted=True,
                        reason=link.reason,
                        event_type="queued",
                        depth=candidate.depth + 1,
                    )
                )
                next_candidates.append(
                    CrawlCandidate(
                        url=url,
                        parent_url=page.final_url,
                        link_text=link_text,
                        depth=candidate.depth + 1,
                        priority=link.score,
                        reason=link.reason,
                    )
                )
            link_decisions.extend(_unselected_interesting_link_traces(page, selected_urls, candidate.depth + 1, self.settings.max_links_per_page))
            frontier_events.extend(_digest_rejected_frontier_events(page.final_url, digest, selected_urls, candidate.depth + 1))
            recovery_candidates, recovery_link_decisions, recovery_frontier_events = _self_recovery_candidates_from_page(
                company=company,
                start_url=start_url,
                page=page,
                digest=digest,
                selected_urls=selected_urls,
                visited=visited,
                depth=candidate.depth + 1,
                allowed_domains=self.settings.allowed_external_domains,
                limit=self.settings.max_links_per_page,
            )
            if recovery_candidates:
                next_candidates.extend(recovery_candidates)
                link_decisions.extend(recovery_link_decisions)
                frontier_events.extend(recovery_frontier_events)
                verifier_notes.append(
                    "self_recovery_enqueued: "
                    + ", ".join(item.url for item in sorted(recovery_candidates, key=lambda value: value.priority, reverse=True)[:5])
                )
                if len(retry_attempts) < self.settings.max_retry_attempts:
                    retry_attempts.append(
                        RetryAttemptTrace(
                            attempt=len(retry_attempts) + 1,
                            trigger="frontier_self_diagnosis",
                            action="enqueue_recovery_links",
                            reason="Frontier planning had no/weak usable links, so the agent recovered cohort/detail URLs from raw page evidence.",
                            queued_urls=[item.url for item in sorted(recovery_candidates, key=lambda value: value.priority, reverse=True)[:8]],
                        )
                    )
            if classification.page_type == "internship_program" and not any(_is_course_detail_candidate(item) for item in next_candidates):
                course_result = self.course_extractor.extract(company, page)
                verifier_notes.extend(course_result.notes)
                job_candidates.extend(course_result.rejected)
                for job in course_result.jobs:
                    verification = self.verifier.verify(job, page, start_url)
                    job_candidates.append(
                        JobCandidateTrace(
                            source_url=verification.job.source_url or page.final_url,
                            title=verification.job.title,
                            category=verification.job.category,
                            status=verification.job.status,
                            accepted=verification.accepted,
                            rejection_reasons=verification.reasons,
                            evidence_text=verification.job.evidence_text,
                            confidence=verification.job.confidence,
                        )
                    )
                    verifier_notes.extend(verification.reasons)
                    if verification.accepted:
                        jobs.append(verification.job)
                    else:
                        errors.append(f"Rejected course index job candidate from {page.final_url}: {job.title} ({'; '.join(verification.reasons)})")
            frontier.extend(next_candidates)

        deduped_jobs = _dedupe_jobs(jobs)
        frontier_left = frontier.snapshot()
        status, confidence, outcome_reason = _decide_outcome(deduped_jobs, evidence, frontier_left, job_candidates, page_visits, digest_traces, errors)
        if not termination_reason:
            termination_reason = outcome_reason
        if not deduped_jobs:
            retry_attempts.extend(_plan_retry_attempts(status, frontier_left, digest_traces, errors, self.settings.max_retry_attempts))
        if datetime.now(tz=UTC) < started_at:
            errors.append("clock skew detected")
        debug_report = RunDebugReport(
            why_no_jobs=_explain_outcome(status, deduped_jobs, evidence, frontier_left, job_candidates, page_visits),
            page_visits=page_visits,
            link_decisions=link_decisions[:300],
            job_candidates=job_candidates,
            digests=digest_traces,
            frontier_events=frontier_events[:800],
            retry_attempts=retry_attempts,
            open_signals=_signal_snippets(evidence, OPEN_TERMS),
            close_signals=_signal_snippets(evidence, CLOSED_TERMS),
            frontier_left=frontier_left,
            checked_urls=checked_urls,
            errors=[*errors, *self.decisions.notes],
            verifier_notes=_dedupe_strings(verifier_notes)[:80],
            termination_reason=termination_reason,
        )
        return SearchOutcome(
            company=company,
            status=status,
            confirmed_start_url=start_url,
            checked_urls=checked_urls,
            jobs=deduped_jobs,
            evidence=evidence[:40],
            frontier=frontier_left,
            confidence=confidence,
            errors=[*errors, *self.decisions.notes],
            debug_report=debug_report,
        )


def pipeline_status(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    return {
        "name": "search-assisted-frontier-agent",
        "architecture": "Evidence-driven autonomous crawler agent: fetch/render + PageDigest + early audit + priority frontier + LLM structured decisions + verifier + self-diagnosis",
        "search_provider": settings.search_provider,
        "llm": {
            "provider": settings.decision_llm_provider,
            "json_mode": settings.llm_json_mode,
            "repair_json": settings.llm_repair_json,
            "raw_preview_chars": settings.llm_raw_preview_chars,
            "base_url": settings.local_llm_base_url,
            "model": settings.local_llm_model,
            "api_base_url": settings.api_llm_base_url,
            "api_model": settings.api_llm_model,
            "api_configured": bool(settings.api_llm_base_url and settings.api_llm_model and settings.api_llm_api_key),
            "local": {
                "base_url": settings.local_llm_base_url,
                "model": settings.local_llm_model,
                "configured": bool(settings.local_llm_base_url and settings.local_llm_model),
            },
            "api": {
                "base_url": settings.api_llm_base_url,
                "model": settings.api_llm_model,
                "configured": bool(settings.api_llm_base_url and settings.api_llm_model and settings.api_llm_api_key),
            },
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
            "VERIFY_EVIDENCE",
            "WRITE_DEBUG_REPORT",
            "SAVE_TO_DB",
            "DONE",
        ],
        "limits": {
            "max_depth": settings.max_depth,
            "max_pages_per_company": settings.max_pages_per_company,
            "max_links_per_page": settings.max_links_per_page,
            "min_link_score": settings.min_link_score,
            "max_seconds_per_company": settings.max_seconds_per_company,
            "max_retry_attempts": settings.max_retry_attempts,
            "max_render_seconds": settings.max_render_seconds,
            "max_interactions_per_page": settings.max_interactions_per_page,
            "digest_top_blocks": settings.digest_top_blocks,
            "digest_top_links": settings.digest_top_links,
            "browser_fallback": settings.browser_fallback,
        },
    }


def _should_try_extract_jobs(classification, page: FetchedPage) -> bool:
    if classification.recommended_action == "extract_jobs":
        if _looks_like_generic_recruiting_entry_without_openings(page):
            return False
        return True
    if classification.page_type in {"job_detail", "job_list"}:
        if classification.page_type == "job_list" and _looks_like_generic_recruiting_entry_without_openings(page):
            return False
        return True
    if classification.page_type != "internship_program" or not classification.has_target_info:
        return False
    url = normalize_url(page.final_url).lower().rstrip("/")
    if re.search(r"/recruit/\d{4}$", url) or re.search(r"/recruit/\d{4}/contents/internship$", url):
        return False
    if url.endswith("/graduates/event") or url.endswith("/graduates/internship"):
        return False
    return True


def _looks_like_generic_recruiting_entry_without_openings(page: FetchedPage) -> bool:
    url = normalize_url(page.final_url).lower().rstrip("/")
    if not re.search(r"/recruit$|/careers?$", url):
        return False
    text = f"{page.title} {(page.text or '')[:3500]} {' '.join(f'{link.url} {link.text}' for link in page.links[:80])}"
    if contains_any(text, ["インターン", "インターンシップ", "internship", "open positions", "応募受付期間", "募集期間", "募集中"]):
        return False
    return contains_any(text, ["採用サイトをオープン", "20", "新卒", "採用", "recruit"])


def _should_bypass_llm_link_selection_for_recovery(classification, page: FetchedPage, digest: PageDigest) -> bool:
    if not getattr(classification, "should_continue", False):
        return False
    if digest.open_signals:
        return False
    if any(link.accepted and link.score >= 0.55 for link in digest.candidate_links):
        return False
    if _looks_like_generic_recruiting_entry_without_openings(page):
        return True
    return _has_high_confidence_self_recovery_link(page, digest)


def _has_high_confidence_self_recovery_link(page: FetchedPage, digest: PageDigest) -> bool:
    raw_links: list[tuple[str, str, str]] = []
    raw_links.extend((link.url, link.text, "raw page link") for link in page.links)
    raw_links.extend((link.url, link.text, link.context) for link in digest.candidate_links)
    raw_links.extend(_inferred_cohort_root_links(page))
    return any(_self_recovery_score(normalize_url(url, page.final_url), text, context)[0] >= 0.75 for url, text, context in raw_links)


def _decision_model_note(settings: Settings) -> str:
    provider = (settings.decision_llm_provider or "local").strip().lower()
    model = settings.api_llm_model if provider == "api" else settings.local_llm_model
    return f"decision_llm_provider={provider} model={model or 'unconfigured'}"


def _digest_trace(digest: PageDigest) -> DigestTrace:
    return DigestTrace(
        url=digest.final_url,
        rendered=digest.rendered,
        render_method=digest.render_method,
        block_count=len(digest.high_signal_blocks),
        link_count=len(digest.candidate_links),
        action_count=len(digest.candidate_actions),
        top_blocks_json=_json_dumps([block.model_dump() for block in digest.high_signal_blocks[:8]]),
        top_links_json=_json_dumps([link.model_dump() for link in digest.candidate_links[:20]]),
        open_signals_json=_json_dumps(digest.open_signals),
        closed_signals_json=_json_dumps(digest.closed_signals),
        noise_removed_json=_json_dumps(digest.noise_removed[:20]),
        uncertainties_json=_json_dumps(digest.uncertainties),
    )


def _digest_link_text(digest: PageDigest, url: str) -> str:
    normalized = normalize_url(url, digest.final_url)
    for link in digest.candidate_links:
        if normalize_url(link.url, digest.final_url) == normalized:
            return link.text
    return ""


def _digest_rejected_frontier_events(from_url: str, digest: PageDigest, selected_urls: set[str], depth: int) -> list[FrontierEventTrace]:
    events: list[FrontierEventTrace] = []
    for link in digest.candidate_links:
        if link.url in selected_urls:
            continue
        if link.score < 0.2:
            continue
        events.append(
            FrontierEventTrace(
                from_url=from_url,
                to_url=link.url,
                link_text=link.text,
                priority=link.score,
                accepted=False,
                reason="early audit rejected or LLM did not select: " + ", ".join(link.reasons[:4]),
                event_type="rejected",
                depth=depth,
            )
        )
    return events[:40]


def _self_recovery_candidates_from_page(
    company: str,
    start_url: str,
    page: FetchedPage,
    digest: PageDigest,
    selected_urls: set[str],
    visited: set[str],
    depth: int,
    allowed_domains: list[str],
    limit: int,
) -> tuple[list[CrawlCandidate], list[LinkDecisionTrace], list[FrontierEventTrace]]:
    candidates_by_url: dict[str, CrawlCandidate] = {}
    link_traces: list[LinkDecisionTrace] = []
    frontier_events: list[FrontierEventTrace] = []
    raw_links: list[tuple[str, str, str]] = []

    for link in page.links:
        raw_links.append((link.url, link.text, "raw page link"))
    for link in digest.candidate_links:
        raw_links.append((link.url, link.text, link.context or "digest candidate link"))
    for url, text, context in _inferred_cohort_root_links(page):
        raw_links.append((url, text, context))

    seen_raw: set[str] = set()
    for raw_url, link_text, context in raw_links:
        url = normalize_url(raw_url, page.final_url)
        if not url or url in seen_raw:
            continue
        seen_raw.add(url)
        if url in visited or url in selected_urls:
            continue
        score, reason = _self_recovery_score(url, link_text, context)
        if score < 0.55:
            continue
        accepted = _is_allowed_next_url(url, start_url, page.final_url, link_text, company, allowed_domains)
        link_traces.append(
            LinkDecisionTrace(
                from_url=page.final_url,
                to_url=url,
                link_text=link_text,
                score=score,
                accepted=accepted,
                reason=("self-recovery: " + reason) if accepted else "self-recovery rejected: outside confirmed site or allowed ATS domains",
                depth=depth,
            )
        )
        frontier_events.append(
            FrontierEventTrace(
                from_url=page.final_url,
                to_url=url,
                link_text=link_text,
                priority=score,
                accepted=accepted,
                reason=("self-recovery: " + reason) if accepted else "outside confirmed site or allowed ATS domains",
                event_type="self_recovery_queued" if accepted else "self_recovery_rejected",
                depth=depth,
            )
        )
        if not accepted:
            continue
        current = candidates_by_url.get(url)
        candidate = CrawlCandidate(
            url=url,
            parent_url=page.final_url,
            link_text=link_text,
            depth=depth,
            priority=score,
            reason="self-recovery: " + reason,
        )
        if current is None or candidate.priority > current.priority:
            candidates_by_url[url] = candidate

    candidates = sorted(candidates_by_url.values(), key=lambda item: item.priority, reverse=True)[:limit]
    accepted_urls = {item.url for item in candidates}
    link_traces = [trace for trace in link_traces if trace.accepted and trace.to_url in accepted_urls][:limit]
    frontier_events = [event for event in frontier_events if event.accepted and event.to_url in accepted_urls][:limit]
    return candidates, link_traces, frontier_events


def _self_recovery_score(url: str, link_text: str, context: str) -> tuple[float, str]:
    haystack = f"{url} {link_text} {context}"
    lower = haystack.lower()
    score = 0.0
    reasons: list[str] = []

    if re.search(r"/recruit/20\d{2}/?$", lower):
        score += 0.95
        reasons.append("cohort recruiting root URL")
    if re.search(r"/recruit/20\d{2}/contents/internship/?$", lower):
        score += 0.95
        reasons.append("cohort internship parent URL")
    if "/contents/internship/" in lower:
        score += 0.85
        reasons.append("internship detail URL")
    if re.search(r"/graduates/(event|internship)/", lower):
        score += 0.75
        reasons.append("graduate internship/event detail URL")
    if re.search(r"20\d{2}年卒|20\d{2}卒|20\d{2}年入社", haystack):
        score += 0.35
        reasons.append("cohort year signal")
    if contains_any(haystack, ["採用サイトをオープン", "新卒採用サイト", "新卒向け採用サイト", "new graduate", "graduates"]):
        score += 0.35
        reasons.append("new graduate recruiting site signal")
    if contains_any(haystack, ["インターン", "インターンシップ", "internship", "intern"]):
        score += 0.45
        reasons.append("internship signal")
    if contains_any(haystack, ["応募", "エントリー", "募集", "open positions", "employment_type=internship", "employment_type=internships"]):
        score += 0.25
        reasons.append("open/apply signal")
    if contains_any(
        haystack,
        [
            "itソリューション",
            "it solution",
            "dxエキスパート",
            "dx expert",
            "セキュリティ",
            "security",
            "エンジニア",
            "engineer",
            "software",
            "machine learning",
            "ai-ml",
            "tech camp",
            "夏の陣",
        ],
    ):
        score += 0.2
        reasons.append("technical target signal")

    if contains_any(
        haystack,
        [
            "people_culture",
            "/special/people",
            "/special/woman",
            "/special/workinlife",
            "社員インタビュー",
            "社長メッセージ",
            "女性活躍",
            "会社紹介パンフレット",
            "nri_document",
            "/contents/about/",
            "/contents/members/",
            "/contents/institution/",
            "faq",
            "よくある質問",
            "ニュース",
            "news",
            "blog",
        ],
    ):
        score -= 0.65
        reasons.append("low-value content/navigation signal")

    score = max(0.0, min(score, 0.99))
    if not reasons:
        reasons.append("no recoverable signal")
    return score, ", ".join(reasons)


def _inferred_cohort_root_links(page: FetchedPage) -> list[tuple[str, str, str]]:
    final_url = normalize_url(page.final_url)
    if not final_url:
        return []
    text = " ".join([page.title, page.text, " ".join(f"{link.url} {link.text}" for link in page.links)])
    years = sorted(set(re.findall(r"20(?:2[7-9]|3[0-2])", text)))
    if not years:
        return []
    match = re.match(r"^(https?://[^?#]+?/recruit)/?$", final_url)
    if not match:
        return []
    base = match.group(1).rstrip("/")
    return [
        (
            f"{base}/{year}/",
            f"{year} inferred cohort recruiting root",
            "self diagnosis inferred cohort URL from recruiting homepage year signals",
        )
        for year in years
    ]


def _decide_outcome(
    jobs: list,
    evidence: list[EvidenceItem],
    frontier_left: list[CrawlCandidate],
    job_candidates: list[JobCandidateTrace],
    page_visits: list[PageVisitTrace],
    digests: list[DigestTrace],
    errors: list[str],
) -> tuple[str, float, str]:
    if jobs:
        return "found_openings", max(job.confidence for job in jobs), f"business complete: found {len(jobs)} verified opening(s)"
    if any("max seconds" in error.lower() or "crawl limit" in error.lower() or "fetch_failed" in error.lower() or "timeout" in error.lower() for error in errors):
        return "technical_incomplete", 0.35, "technical incomplete: crawl/fetch/model budget failed before business completion"
    if frontier_left:
        has_open = any(trace.open_signals_json != "[]" for trace in digests)
        if has_open:
            return "recruiting_page_found_need_detail_retry", 0.5, "business incomplete: high-value frontier remains after open evidence"
        return "uncertain_need_retry", 0.42, "business incomplete: unvisited frontier remains"
    if _has_strong_no_opening_evidence(evidence):
        return "strong_no_opening", 0.78, "business complete: strong no-opening evidence and no frontier left"
    if job_candidates and all(not candidate.accepted for candidate in job_candidates):
        return "manual_review_needed", 0.45, "manual review: candidates were extracted but rejected"
    if page_visits and all(visit.fetch_status in {"blocked", "login_required"} or visit.page_type == "login_required" for visit in page_visits):
        return "blocked_or_login_required", 0.35, "blocked/login required"
    if evidence or digests:
        return "uncertain_need_retry", 0.4, "uncertain: recruiting evidence exists but no verified job or no-opening proof"
    return "error", 0.2, "error: no useful pages checked"


def _plan_retry_attempts(
    status: str,
    frontier_left: list[CrawlCandidate],
    digests: list[DigestTrace],
    errors: list[str],
    max_attempts: int,
) -> list[RetryAttemptTrace]:
    attempts: list[RetryAttemptTrace] = []
    if max_attempts <= 0:
        return attempts
    queued = [item.url for item in sorted(frontier_left, key=lambda item: item.priority, reverse=True)[:8]]
    if status == "technical_incomplete":
        attempts.append(
            RetryAttemptTrace(
                attempt=1,
                trigger="technical_incomplete",
                action="retry_with_more_budget_or_render",
                reason="Technical stop/error occurred before business completion.",
                queued_urls=queued,
            )
        )
    elif status in {"uncertain_need_retry", "recruiting_page_found_need_detail_retry"}:
        action = "detail_first_retry" if queued else "search_retry"
        attempts.append(
            RetryAttemptTrace(
                attempt=1,
                trigger=status,
                action=action,
                reason="Open/recruiting evidence exists but verified openings were not extracted.",
                queued_urls=queued,
            )
        )
    if len(attempts) < max_attempts and any(trace.uncertainties_json != "[]" for trace in digests):
        attempts.append(
            RetryAttemptTrace(
                attempt=len(attempts) + 1,
                trigger="digest_uncertainty",
                action="render_retry",
                reason="Digest reported uncertainty such as JS-heavy or missing links.",
                queued_urls=queued,
            )
        )
    return attempts[:max_attempts]


def _json_dumps(value) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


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
    page = FetchedPage(url=page_url or job.source_url, final_url=page_url or job.source_url, title=job.title, text=job.evidence_text)
    return EvidenceVerifier().verify(job, page, start_url).accepted


def _expanded_start_candidates(start_url: str) -> tuple[list[CrawlCandidate], list[str]]:
    candidates = [
        CrawlCandidate(
            url=start_url,
            parent_url=None,
            link_text="confirmed start url",
            depth=0,
            priority=1.0,
            reason="User-confirmed start URL.",
        )
    ]
    notes: list[str] = []
    cohort_root = _cohort_root_from_internship_path(start_url)
    if cohort_root and cohort_root != start_url:
        candidates.append(
            CrawlCandidate(
                url=cohort_root,
                parent_url=start_url,
                link_text="cohort root fallback",
                depth=0,
                priority=0.95,
                reason="cohort root fallback from internship path",
            )
        )
        notes.append(f"expanded_start_url: {cohort_root} (cohort root fallback from internship path)")
    return candidates, notes


def _cohort_root_from_internship_path(url: str) -> str:
    normalized = normalize_url(url)
    match = re.match(r"^(https?://[^/]+(?:/[^/]+)*/recruit/\d{4})/contents/internship/?$", normalized)
    if not match:
        return ""
    return normalize_url(match.group(1) + "/")


def _is_course_detail_candidate(candidate: CrawlCandidate) -> bool:
    haystack = f"{candidate.url} {candidate.link_text} {candidate.reason}".lower()
    return bool(
        re.search(r"/contents/internship/(it|dx|security)/?$", haystack)
        or any(token in haystack for token in ["it solution", "dx expert", "security", "itソリューション", "dxエキスパート", "セキュリティコース"])
    )


def _is_allowed_next_url(
    url: str,
    start_url: str,
    current_url: str,
    link_text: str,
    company: str,
    allowed_domains: list[str],
) -> bool:
    if not url or is_blocked_domain(url):
        return False
    if is_same_site_or_allowed(url, start_url, allowed_domains):
        return True
    if is_same_site_or_allowed(url, current_url, allowed_domains):
        return True
    return _is_official_recruiting_bridge(url, start_url, current_url, link_text, company)


def _is_official_recruiting_bridge(url: str, start_url: str, current_url: str, link_text: str, company: str) -> bool:
    target_host = host(url)
    if not target_host:
        return False
    haystack = f"{url} {link_text}".lower()
    if not contains_any(
        haystack,
        ["採用", "新卒", "インターン", "インターンシップ", "recruit", "career", "careers", "2027", "2028", "2029"],
    ):
        return False
    if any(token in haystack for token in ["salary", "review", "口コミ", "評判", "news", "press"]):
        return False

    source_tokens = _domain_company_tokens(start_url) | _domain_company_tokens(current_url) | _company_tokens(company)
    target_tokens = _domain_company_tokens(url)
    if source_tokens & target_tokens:
        return True
    return target_host.startswith(("working.", "recruit.", "career.", "careers.", "jobs."))


def _domain_company_tokens(url: str) -> set[str]:
    hostname = host(url)
    tokens = set(re.findall(r"[a-z0-9]{3,}", hostname.lower()))
    generic = {"www", "com", "co", "jp", "corp", "career", "careers", "recruit", "working", "jobs", "global"}
    return {token for token in tokens if token not in generic}


def _company_tokens(company: str) -> set[str]:
    tokens = set(re.findall(r"[a-z0-9]{3,}", company.lower()))
    generic = {"inc", "corp", "corporation", "company", "group", "japan"}
    return {token for token in tokens if token not in generic}


def _dedupe_jobs(jobs):
    seen: set[str] = set()
    unique = []
    for job in jobs:
        key = _job_identity_key(job)
        if key in seen:
            continue
        seen.add(key)
        unique.append(job)
    return unique


def _job_identity_key(job) -> str:
    apply_url = normalize_url(job.apply_url or "")
    source_url = normalize_url(job.source_url or "")
    title = re.sub(r"\s+", " ", (job.title or "").strip().lower())
    company = re.sub(r"\s+", " ", (job.company or "").strip().lower())
    location = re.sub(r"\s+", " ", (job.location or "").strip().lower())
    if _looks_like_generic_apply_url(apply_url):
        return "|".join(["generic-apply", company, title, location, source_url])
    if apply_url:
        return apply_url.lower()
    if source_url:
        return "|".join(["source-title", company, title, location, source_url])
    return "|".join([company, title, location])


def _looks_like_generic_apply_url(url: str) -> bool:
    lower = (url or "").lower()
    generic_markers = [
        "ac.ebis.ne.jp",
        "tr_set.php",
        "tracking",
        "track",
        "redirect",
        "login",
        "personal",
        "mypage",
    ]
    return any(marker in lower for marker in generic_markers)


def _has_strong_no_opening_evidence(evidence: list[EvidenceItem]) -> bool:
    return any(item.kind == "no_openings" or contains_any(item.text, CLOSED_TERMS) for item in evidence)


def _page_visit_trace(candidate: CrawlCandidate, page: FetchedPage, classification=None) -> PageVisitTrace:
    return PageVisitTrace(
        url=candidate.url,
        final_url=page.final_url or candidate.url,
        parent_url=candidate.parent_url,
        depth=candidate.depth,
        priority=candidate.priority,
        fetch_status=page.status,
        http_status=page.http_status,
        page_type=getattr(classification, "page_type", ""),
        recommended_action=getattr(classification, "recommended_action", ""),
        should_continue=bool(getattr(classification, "should_continue", False)),
        confidence=float(getattr(classification, "confidence", 0.0) or 0.0),
        evidence_text=str(getattr(classification, "evidence_text", "") or page.error or "")[:800],
        error=page.error,
    )


def _link_text_for_url(page: FetchedPage, url: str) -> str:
    normalized = normalize_url(url, page.final_url)
    for link in page.links:
        if normalize_url(link.url, page.final_url) == normalized:
            return link.text
    return ""


def _unselected_interesting_link_traces(
    page: FetchedPage,
    selected_urls: set[str],
    depth: int,
    limit: int,
) -> list[LinkDecisionTrace]:
    traces: list[LinkDecisionTrace] = []
    interesting_terms = [
        "career",
        "careers",
        "recruit",
        "jobs",
        "採用",
        "新卒",
        "インターン",
        "intern",
        "募集",
        "エンジニア",
    ]
    for link in page.links:
        if len(traces) >= limit:
            break
        url = normalize_url(link.url, page.final_url)
        if not url or url in selected_urls:
            continue
        if not contains_any(f"{url} {link.text}", interesting_terms):
            continue
        traces.append(
            LinkDecisionTrace(
                from_url=page.final_url,
                to_url=url,
                link_text=link.text,
                score=0.0,
                accepted=False,
                reason="not selected by link selector",
                depth=depth,
            )
        )
    return traces


def _signal_snippets(evidence: list[EvidenceItem], terms: list[str]) -> list[str]:
    snippets: list[str] = []
    for item in evidence:
        if not contains_any(item.text, terms):
            continue
        snippets.append(f"{item.url}: {_shorten(item.text, 220)}")
    return _dedupe_strings(snippets)[:30]


def _explain_outcome(
    status: str,
    jobs: list,
    evidence: list[EvidenceItem],
    frontier_left: list[CrawlCandidate],
    job_candidates: list[JobCandidateTrace],
    page_visits: list[PageVisitTrace],
) -> str:
    if jobs:
        return f"Found {len(jobs)} verified target internship opening(s)."
    rejected = [candidate for candidate in job_candidates if not candidate.accepted]
    if rejected:
        reasons = _dedupe_strings(reason for candidate in rejected for reason in candidate.rejection_reasons)
        return "Candidate jobs were extracted but rejected by verifier: " + "; ".join(reasons[:8])
    if status in {"no_openings_found", "strong_no_opening"}:
        return "No verified openings remained after all queued links were checked; strong no-opening evidence was found."
    if status == "technical_incomplete":
        return "Technical limits or fetch/model failures stopped the crawl before the business question was answered."
    if status == "recruiting_page_found_need_detail_retry":
        return "Open recruiting evidence was found, but detail pages still need retry before declaring final coverage."
    if status == "uncertain_need_retry":
        return "Crawler found recruiting evidence but not enough proof for openings or no-openings; retry/manual review is needed."
    if status == "manual_review_needed":
        return "Extracted candidates or page evidence require manual review before accepting or rejecting."
    if status == "blocked_or_login_required":
        return "Relevant pages appear blocked or login-gated."
    if frontier_left:
        return f"No verified jobs yet; {len(frontier_left)} candidate link(s) remained when crawl limits stopped the run."
    if page_visits and all(visit.page_type in {"irrelevant", "login_required"} for visit in page_visits if visit.page_type):
        return "Visited pages were classified as irrelevant or login-gated."
    if _has_strong_no_opening_evidence(evidence):
        return "Closed/no-opening signals were found, but evidence was not strong enough to mark the whole company as closed."
    return "Crawler reached recruiting pages but did not extract a verified SE/MLE/Agent internship."


def _dedupe_strings(items) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for item in items:
        value = str(item).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        unique.append(value)
    return unique


def _shorten(text: str, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text[:max_chars]
