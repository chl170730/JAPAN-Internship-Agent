from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings, get_settings
from app.core.llm import LLMUnavailable, LocalLLM, OpenAICompatibleLLM, api_llm
from app.core.models import (
    DigestLink,
    ExtractedLink,
    FetchedPage,
    JobOpening,
    PageBlock,
    PageDigest,
    PageClassification,
    SearchQueryPlan,
    SearchResult,
    SelectedLink,
    SourceCandidate,
)
from app.core.text_rules import (
    AGENT_TERMS,
    CLOSED_TERMS,
    INTERNSHIP_TERMS,
    JAPAN_TERMS,
    LOGIN_TERMS,
    MLE_TERMS,
    OPEN_TERMS,
    SE_TERMS,
    classify_category,
    clean_text,
    contains_any,
    infer_open_status,
    has_japan_context,
    has_strong_internship_context,
    is_target_job_text,
)
from app.core.url_rules import looks_like_job_board_noise, looks_like_recruiting_url, normalize_url


JSON_ONLY = "Return strict JSON only. Output exactly one JSON object. No markdown, no commentary, no empty response."


class DecisionEngine:
    def __init__(self, settings: Settings | None = None, llm: OpenAICompatibleLLM | None = None) -> None:
        self.settings = settings or get_settings()
        self.llm = llm or _decision_llm(self.settings)
        self.notes: list[str] = []
        self.llm_diagnostics_history: list[dict[str, Any]] = []
        self.llm_disabled = False

    async def generate_queries(self, company: str) -> SearchQueryPlan:
        system = f"""{JSON_ONLY}
You generate Japanese web search queries for official Japan recruiting pages and internship pages.
Use Japanese recruiting wording such as 採用, 新卒, インターンシップ, エンジニア, 技術職, 2028卒.
Do not generate English-only queries like "careers internship software engineer".
The target jobs are SE, MLE, and AI agent/LLM product engineering internships in Japan.
Schema: {{"queries": ["..."]}}"""
        user = _json_payload(
            {
                "task": "generate_japanese_recruiting_queries",
                "company_query": company,
                "requirements": [
                    "Generate 6 diverse Japanese queries.",
                    "Include graduation-year terms such as 2028卒 when useful.",
                    "Do not use English-only careers/internship phrasing.",
                ],
            }
        )
        try:
            payload = await self._json_chat(system, user)
            queries = [str(item) for item in payload.get("queries", []) if str(item).strip()]
            japanese_queries = _japanese_recruiting_queries([*queries, *_deterministic_queries(company)])
            if japanese_queries:
                return SearchQueryPlan(company_query=company, queries=japanese_queries[:10])
        except Exception as exc:
            self._note_or_raise(f"LLM query generation unavailable; using deterministic queries: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return SearchQueryPlan(company_query=company, queries=_deterministic_queries(company))

    async def rank_search_results(self, company: str, results: list[SearchResult]) -> list[SourceCandidate]:
        fallback = self._rank_search_results_fallback(results)
        system = f"""{JSON_ONLY}
Rank search results as source URLs for a Japan internship crawler.
Prefer official company recruiting/careers pages and mainstream ATS/job pages.
Reject blogs, reviews, random articles, salary sites, and unrelated companies.
Schema: {{"candidates":[{{"url":"...","title":"...","snippet":"...","source_type":"official_recruiting_page|official_company_page|mainstream_job_site|unknown","confidence":0.0,"reason":"..."}}]}}"""
        user = _json_payload(
            {
                "task": "rank_search_results",
                "company": company,
                "results": [item.model_dump() for item in results[:20]],
            }
        )
        try:
            payload = await self._json_chat(system, user)
            candidates = [SourceCandidate.model_validate(item) for item in payload.get("candidates", [])]
            candidates = [item for item in candidates if not looks_like_job_board_noise(item.url, item.title, item.snippet)]
            if candidates:
                return _merge_candidates(candidates, fallback)[:8]
        except Exception as exc:
            self._note_or_raise(f"LLM search ranking unavailable; using deterministic ranking: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return fallback

    async def classify_page(self, company: str, page: FetchedPage) -> PageClassification:
        preview = clean_text(page.text, 7000)
        system = f"""{JSON_ONLY}
Classify one crawled page for a Japan SE/MLE/Agent internship search.
Schema: {{"page_type":"official_recruiting_home|job_list|job_detail|internship_program|event_or_seminar|new_grad_page|no_openings|login_required|external_ats_redirect|irrelevant|unknown","has_target_info":true,"should_continue":true,"confidence":0.0,"evidence_text":"short quote/paraphrase","recommended_action":"extract_jobs|select_next_links|stop_this_branch|mark_no_openings|manual_review"}}"""
        user = _json_payload(
            {
                "task": "classify_crawled_page",
                "company": company,
                "page": {
                    "url": page.final_url,
                    "title": page.title,
                    "text_preview": preview,
                    "links_preview": [item.model_dump() for item in page.links[:30]],
                },
            }
        )
        try:
            payload = await self._json_chat(system, user)
            classification = _coerce_page_classification(payload)
            return _guard_page_classification(page, classification)
        except Exception as exc:
            self._note_or_raise(f"LLM page classification unavailable; using deterministic classification: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
            return self._classify_page_fallback(page)

    async def classify_digest(self, company: str, page: FetchedPage, digest: PageDigest) -> PageClassification:
        if self.__class__.classify_page is not DecisionEngine.classify_page:
            return await self.classify_page(company, page)
        fallback = self._classify_page_fallback(_digest_as_page(page, digest))
        if _digest_classification_is_decisive(fallback, digest):
            return fallback
        system = f"""{JSON_ONLY}
Classify one crawled PageDigest for a Japan SE/MLE/Agent internship search.
Use only the provided digest evidence. Distinguish true no-opening evidence from technical uncertainty.
Schema: {{"page_type":"official_recruiting_home|job_list|job_detail|internship_program|event_or_seminar|new_grad_page|no_openings|login_required|external_ats_redirect|irrelevant|unknown","has_target_info":true,"should_continue":true,"confidence":0.0,"evidence_text":"short quote/paraphrase","recommended_action":"extract_jobs|select_next_links|stop_this_branch|mark_no_openings|manual_review"}}"""
        user = _json_payload(
            {
                "task": "classify_page_digest",
                "company": company,
                "digest": _digest_payload(digest),
            }
        )
        try:
            payload = await self._json_chat(system, user)
            classification = _coerce_page_classification(payload)
            return _guard_page_classification(_digest_as_page(page, digest), classification)
        except Exception as exc:
            self._note_or_raise(f"LLM digest classification unavailable; using deterministic classification: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
            return self._classify_page_fallback(_digest_as_page(page, digest))

    async def select_links(self, company: str, page: FetchedPage, links: list[ExtractedLink]) -> list[SelectedLink]:
        candidates = links[:80]
        system = f"""{JSON_ONLY}
Select which links should be visited next by a bounded recruiting crawler.
Score links likely to contain Japan internships, engineer internships, jobs, new-grad technical programs, or official ATS pages.
Do not select unrelated news/blog/review/salary pages.
Schema: {{"selected_links":[{{"url":"...","score":0.0,"reason":"..."}}]}}"""
        user = _json_payload(
            {
                "task": "select_frontier_links",
                "company": company,
                "current_page": {
                    "url": page.final_url,
                    "title": page.title,
                    "text_preview": clean_text(page.text, 1800),
                },
                "links": [item.model_dump() for item in candidates],
            }
        )
        try:
            payload = await self._json_chat(system, user)
            selected = [SelectedLink.model_validate(item) for item in payload.get("selected_links", [])]
            selected = [item for item in selected if item.score >= self.settings.min_link_score]
            if selected:
                return _merge_selected_links(selected, self._select_links_fallback(links), self.settings.max_links_per_page)
        except Exception as exc:
            self._note_or_raise(f"LLM link selection unavailable; using deterministic link scoring: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return self._select_links_fallback(links)

    async def select_digest_links(self, company: str, page: FetchedPage, digest: PageDigest) -> list[SelectedLink]:
        if self.__class__.select_links is not DecisionEngine.select_links:
            return await self.select_links(company, page, page.links)
        fallback = _selected_from_digest(digest, self.settings.max_links_per_page)
        if _has_decisive_digest_frontier(fallback):
            return fallback
        system = f"""{JSON_ONLY}
Select next URLs from a PageDigest frontier. Prefer details with internship/open/technical evidence.
Reject broad navigation, history-only, interview, video, news, IR, sustainability, FAQ, and footer links.
Schema: {{"selected_links":[{{"url":"...","score":0.0,"reason":"..."}}]}}"""
        user = _json_payload(
            {
                "task": "select_digest_frontier_links",
                "company": company,
                "digest": _digest_payload(digest),
            }
        )
        try:
            payload = await self._json_chat(system, user)
            selected = [SelectedLink.model_validate(item) for item in payload.get("selected_links", [])]
            selected = [item for item in selected if item.score >= self.settings.min_link_score]
            if selected:
                return _merge_selected_links(selected, fallback, self.settings.max_links_per_page)
        except Exception as exc:
            self._note_or_raise(f"LLM digest link selection unavailable; using digest frontier scoring: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return fallback

    async def extract_jobs(self, company: str, page: FetchedPage) -> list[JobOpening]:
        preview = clean_text(page.text, 10000)
        system = f"""{JSON_ONLY}
Extract only evidence-backed Japan internship openings for SE, MLE, or AI Agent/LLM product engineering.
Do not invent jobs. If the page only describes a past/closed program, return [].
A job can be open only when the page has apply/entry/recruiting evidence and no closed/expired signal.
Schema: {{"jobs":[{{"company":"...","title":"...","location":"...","category":"SE|MLE|Agent|Other","tags":["..."],"status":"open|closed|unknown","source_url":"...","apply_url":"...","summary":"...","skills_requirements":"...","deadline":"...","evidence_text":"...","confidence":0.0}}]}}"""
        user = _json_payload(
            {
                "task": "extract_verified_job_candidates",
                "company": company,
                "page": {
                    "url": page.final_url,
                    "title": page.title,
                    "text": preview,
                    "links": [item.model_dump() for item in page.links[:40]],
                },
            }
        )
        try:
            payload = await self._json_chat(system, user)
            jobs = [JobOpening.model_validate(item) for item in payload.get("jobs", [])]
            jobs = [self._normalize_job(company, page, job) for job in jobs if self._job_is_plausible(job, page)]
            if jobs:
                return jobs
        except Exception as exc:
            self._note_or_raise(f"LLM job extraction unavailable; using deterministic extraction: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return self._extract_jobs_fallback(company, page)

    async def extract_jobs_from_digest(self, company: str, page: FetchedPage, digest: PageDigest) -> list[JobOpening]:
        if self.__class__.extract_jobs is not DecisionEngine.extract_jobs:
            return await self.extract_jobs(company, page)
        fallback_jobs = self._extract_jobs_from_digest_fallback(company, page, digest)
        if fallback_jobs:
            return fallback_jobs
        system = f"""{JSON_ONLY}
Extract only evidence-backed Japan internship openings for SE, MLE, or AI Agent/LLM product engineering from this PageDigest.
Do not invent jobs. Split distinct programs in separate high-signal blocks into separate jobs, even when they share one apply/login URL.
If evidence is technical but incomplete, return [] rather than guessing.
Schema: {{"jobs":[{{"company":"...","title":"...","location":"...","category":"SE|MLE|Agent|Other","tags":["..."],"status":"open|closed|unknown","source_url":"...","apply_url":"...","summary":"...","skills_requirements":"...","deadline":"...","evidence_text":"...","confidence":0.0}}]}}"""
        user = _json_payload(
            {
                "task": "extract_jobs_from_page_digest",
                "company": company,
                "digest": _digest_payload(digest),
            }
        )
        try:
            payload = await self._json_chat(system, user)
            jobs = [JobOpening.model_validate(item) for item in payload.get("jobs", [])]
            jobs = [self._normalize_job(company, page, job) for job in jobs if self._job_is_plausible(job, page)]
            if jobs:
                return jobs
        except Exception as exc:
            self._note_or_raise(f"LLM digest job extraction unavailable; using deterministic extraction: {exc}", disable_llm=_should_disable_llm_after_failure(exc))
        return self._extract_jobs_fallback(company, _digest_as_page(page, digest))

    def _extract_jobs_from_digest_fallback(self, company: str, page: FetchedPage, digest: PageDigest) -> list[JobOpening]:
        jobs: list[JobOpening] = []
        for block in digest.high_signal_blocks:
            if block.score < 0.55:
                continue
            block_urls = [link.url for link in block.links]
            text = f"{block.heading} {block.text} {' '.join(block_urls)}"
            if not has_strong_internship_context(block.heading, page.final_url, text):
                continue
            if not is_target_job_text(text, [page.final_url, *block_urls]):
                continue
            title = _title_from_digest_block(block, page)
            if not title or _looks_business_only_internship(title, text):
                continue
            category, tags = classify_category(f"{title} {text}")
            if category == "Other":
                continue
            status, reason = infer_open_status(text)
            if status == "closed":
                continue
            source_url = _best_source_link_for_block(block, page.final_url)
            apply_url = _best_apply_link_from_links(block.links) or _best_apply_link(page) or source_url
            jobs.append(
                JobOpening(
                    company=company,
                    title=title,
                    location=_infer_location(text, page.final_url),
                    category=category,
                    tags=tags,
                    status=status,
                    source_url=source_url,
                    apply_url=apply_url,
                    summary=f"Detected target internship program from high-signal page block. Status: {reason}.",
                    skills_requirements=_infer_skills(text),
                    deadline=_infer_deadline(text),
                    evidence_text=clean_text(block.text, 500),
                    confidence=0.72 if status == "open" else 0.58,
                )
            )
        return _dedupe_job_openings(jobs)

    def _rank_search_results_fallback(self, results: list[SearchResult]) -> list[SourceCandidate]:
        candidates: list[SourceCandidate] = []
        for result in results:
            if looks_like_job_board_noise(result.url, result.title, result.snippet):
                continue
            score = 0.15
            if looks_like_recruiting_url(result.url, result.title, result.snippet):
                score += 0.45
            haystack = f"{result.url} {result.title} {result.snippet}"
            if contains_any(haystack, ["採用", "新卒", "インターン", "技術職", "エンジニア", "募集", "採用情報"]):
                score += 0.3
            if contains_any(haystack, ["2027卒", "2028卒", "2029卒", "2027年卒", "2028年卒", "2029年卒"]):
                score += 0.2
            if contains_any(haystack, ["official", "careers", "recruit"]):
                score += 0.25
            if contains_any(haystack, INTERNSHIP_TERMS):
                score += 0.15
            if ".co.jp" in result.url.lower() or ".jp/" in result.url.lower():
                score += 0.08
            source_type = "official_recruiting_page" if score >= 0.6 else "unknown"
            candidates.append(
                SourceCandidate(
                    url=result.url,
                    title=result.title,
                    snippet=result.snippet,
                    source_type=source_type,
                    confidence=min(score, 0.95),
                    reason="Deterministic ranking from recruiting/internship URL and snippet signals.",
                )
            )
        return sorted(candidates, key=lambda item: item.confidence, reverse=True)[:8]

    def _classify_page_fallback(self, page: FetchedPage) -> PageClassification:
        focused_text = _focused_page_text(page)
        text = f"{page.title} {page.final_url} {focused_text} {(page.text or '')[:5000]}"
        evidence = clean_text(focused_text or page.text, 240)
        if _looks_like_internship_index(page, text):
            return PageClassification(page_type="internship_program", has_target_info=True, should_continue=True, confidence=0.74, evidence_text=evidence, recommended_action="select_next_links")
        has_open_signal = contains_any(text, OPEN_TERMS)
        has_closed_signal = contains_any(text, CLOSED_TERMS)
        if has_closed_signal and not has_open_signal:
            return PageClassification(page_type="no_openings", has_target_info=False, should_continue=False, confidence=0.78, evidence_text=evidence, recommended_action="mark_no_openings")
        if has_strong_internship_context(page.title, page.final_url, page.text) and is_target_job_text(text, [page.final_url]):
            url_lower = page.final_url.lower()
            is_detail_internship_url = "/contents/internship/" in url_lower and not url_lower.rstrip("/").endswith("/contents/internship")
            is_event_index_url = url_lower.rstrip("/").endswith("/graduates/event")
            is_detail_event_url = "/graduates/event/" in url_lower and not is_event_index_url
            is_detail_graduate_internship_url = "/graduates/internship/" in url_lower and not url_lower.rstrip("/").endswith("/graduates/internship")
            if is_event_index_url and page.links:
                return PageClassification(page_type="internship_program", has_target_info=True, should_continue=True, confidence=0.72, evidence_text=evidence, recommended_action="select_next_links")
            if is_detail_internship_url or is_detail_event_url or is_detail_graduate_internship_url:
                return PageClassification(page_type="job_detail", has_target_info=True, should_continue=False, confidence=0.76, evidence_text=evidence, recommended_action="extract_jobs")
            if contains_any(text, ["インターンシップ情報", "view more", "コース", "course"]) and page.links:
                return PageClassification(page_type="internship_program", has_target_info=True, should_continue=True, confidence=0.72, evidence_text=evidence, recommended_action="select_next_links")
            if contains_any(text, OPEN_TERMS):
                return PageClassification(page_type="job_detail", has_target_info=True, should_continue=False, confidence=0.76, evidence_text=evidence, recommended_action="extract_jobs")
            return PageClassification(page_type="internship_program", has_target_info=True, should_continue=True, confidence=0.65, evidence_text=evidence, recommended_action="extract_jobs")
        if contains_any(text, LOGIN_TERMS):
            return PageClassification(page_type="login_required", has_target_info=False, should_continue=False, confidence=0.85, evidence_text=evidence, recommended_action="manual_review")
        if contains_any(text, ["jobs", "job openings", "open positions", "職種", "募集職種", "求人"]):
            return PageClassification(page_type="job_list", has_target_info=True, should_continue=True, confidence=0.68, evidence_text=evidence, recommended_action="extract_jobs")
        if contains_any(text, ["career", "careers", "recruit", "採用", "new graduate", "新卒"]):
            return PageClassification(page_type="official_recruiting_home", has_target_info=False, should_continue=True, confidence=0.7, evidence_text=evidence, recommended_action="select_next_links")
        return PageClassification(page_type="unknown", has_target_info=False, should_continue=True, confidence=0.4, evidence_text=evidence, recommended_action="select_next_links")

    def _select_links_fallback(self, links: list[ExtractedLink]) -> list[SelectedLink]:
        selected: list[SelectedLink] = []
        for link in links:
            haystack = f"{link.url} {link.text}"
            score = 0.0
            lower_url = link.url.lower()
            lower_haystack = haystack.lower()
            if "/internship" in lower_url or "インターン" in lower_haystack:
                score += 0.5
            elif contains_any(haystack, INTERNSHIP_TERMS):
                score += 0.35
            if contains_any(haystack, ["career", "careers", "recruit", "採用", "新卒", "job", "jobs", "募集"]):
                score += 0.3
            if contains_any(haystack, ["採用サイト", "新卒向け", "new graduate", "graduate", "newgrad", "new-grad", "2027", "2028", "2029"]):
                score += 0.2
            if "/contents/internship/" in lower_url:
                score += 0.45
            if contains_any(haystack, ["view more", "it solution", "dx expert", "security", "セキュリティ", "itソリューション", "dxエキスパート", "コース"]):
                score += 0.3
            if "/graduates/event" in lower_url or "/graduates/internship" in lower_url:
                score += 0.35
            if contains_any(haystack, ["tech camp", "夏の陣", "long-term", "short internship", "短期インターン", "長期インターン"]):
                score += 0.3
            if contains_any(haystack, SE_TERMS + MLE_TERMS + AGENT_TERMS):
                score += 0.25
            if contains_any(haystack, JAPAN_TERMS):
                score += 0.1
            if contains_any(haystack, ["news", "blog", "press", "privacy", "terms", "ir", "investor"]):
                score -= 0.25
            if contains_any(haystack, ["people_culture", "woman", "interview", "special/people", "社員紹介", "社風", "culture"]):
                score -= 0.35
            if contains_any(haystack, ["/topics/", "/feature/", "/projects/", "/people/", "社員インタビュー", "プロジェクト紹介"]):
                score -= 0.3
            if score >= self.settings.min_link_score:
                selected.append(SelectedLink(url=link.url, score=min(score, 0.95), reason="Keyword score from link URL/text."))
        return sorted(selected, key=lambda item: item.score, reverse=True)[: self.settings.max_links_per_page]

    def _extract_jobs_fallback(self, company: str, page: FetchedPage) -> list[JobOpening]:
        focused_text = _focused_page_text(page)
        text = f"{page.title} {page.final_url} {focused_text} {(page.text or '')[:5000]}"
        if not has_strong_internship_context(page.title, page.final_url, page.text):
            return []
        if not is_target_job_text(text, [page.final_url]):
            return []
        status, reason = infer_open_status(text)
        category, tags = classify_category(text)
        if category == "Other":
            return []
        title = _compact_title(page.title) or f"{category} Internship"
        if _looks_business_only_internship(title, text):
            return []
        if "コンサルティング" in title and not contains_any(title, ["IT", "DX", "AI", "セキュリティ", "エンジニア", "データ", "ソリューション"]):
            return []
        evidence = clean_text(focused_text or page.text, 500)
        return [
            JobOpening(
                company=company,
                title=title,
                location=_infer_location(text, page.final_url),
                category=category,
                tags=tags,
                status=status,
                source_url=page.final_url,
                apply_url=_best_apply_link(page) or page.final_url,
                summary=f"Detected target internship page. Status: {reason}.",
                skills_requirements=_infer_skills(text),
                evidence_text=evidence,
                confidence=0.55 if status != "unknown" else 0.45,
            )
        ]

    def _normalize_job(self, company: str, page: FetchedPage, job: JobOpening) -> JobOpening:
        if not job.company:
            job.company = company
        if not job.source_url:
            job.source_url = page.final_url
        if not job.apply_url:
            job.apply_url = _best_apply_link(page) or page.final_url
        if not job.evidence_text:
            job.evidence_text = clean_text(page.text, 500)
        return job

    def _job_is_plausible(self, job: JobOpening, page: FetchedPage) -> bool:
        text = f"{job.title} {job.location} {job.summary} {job.skills_requirements} {job.evidence_text}"
        return contains_any(text, INTERNSHIP_TERMS) and has_japan_context(text, [job.source_url, job.apply_url, page.final_url]) and job.category in {"SE", "MLE", "Agent"}

    def _note_or_raise(self, note: str, disable_llm: bool = False) -> None:
        if disable_llm:
            self.llm_disabled = True
        if self.settings.llm_required:
            raise LLMUnavailable(_required_llm_failure_note(note))
        self.notes.append(note)

    async def _json_chat(self, system: str, user: str) -> dict[str, Any]:
        if self.llm_disabled and not self.settings.llm_required:
            raise LLMUnavailable("LLM disabled after a previous failed call in this pipeline run")
        payload = await self.llm.json_chat(system, user)
        self._record_llm_diagnostics()
        return payload

    def _record_llm_diagnostics(self) -> None:
        diagnostics = getattr(self.llm, "diagnostics", None)
        if not callable(diagnostics):
            return
        snapshot = dict(diagnostics())
        if not snapshot:
            return
        self.llm_diagnostics_history.append(snapshot)
        if snapshot.get("json_mode_fallback_used"):
            self.notes.append("LLM JSON mode was rejected by provider; retried once without response_format.")
        if snapshot.get("json_repair_attempted"):
            succeeded = "succeeded" if snapshot.get("json_repair_succeeded") else "failed"
            preview = str(snapshot.get("raw_preview") or "")[: self.settings.llm_raw_preview_chars]
            detail = f" raw_preview={preview!r}" if preview else ""
            self.notes.append(f"LLM JSON repair attempted and {succeeded}.{detail}")


def _compact_title(title: str) -> str:
    title = (title or "").strip()
    for sep in ["|", "｜", "-", "–"]:
        if sep in title:
            title = title.split(sep)[0].strip()
    return title[:120]


def _decision_llm(settings: Settings) -> OpenAICompatibleLLM:
    provider = (settings.decision_llm_provider or "local").strip().lower()
    if provider == "api":
        return api_llm(settings)
    return LocalLLM(settings)


def _should_disable_llm_after_failure(exc: Exception) -> bool:
    if not isinstance(exc, LLMUnavailable):
        return False
    message = str(exc).lower()
    transient_markers = [
        "timeout",
        "timed out",
        "readtimeout",
        "connecttimeout",
        "http 429",
        "http 500",
        "http 502",
        "http 503",
        "http 504",
    ]
    if any(marker in message for marker in transient_markers):
        return False
    fatal_markers = [
        "base url is not configured",
        "model is not configured",
        "connection refused",
        "connecterror",
        "endpoint down",
        "http 401",
        "http 403",
        "unauthorized",
        "forbidden",
    ]
    return any(marker in message for marker in fatal_markers)


def _required_llm_failure_note(note: str) -> str:
    replacements = {
        "unavailable; using deterministic queries": "failed before fallback",
        "unavailable; using deterministic ranking": "failed before fallback",
        "unavailable; using deterministic classification": "failed before fallback",
        "unavailable; using deterministic link scoring": "failed before fallback",
        "unavailable; using deterministic extraction": "failed before fallback",
    }
    for old, new in replacements.items():
        note = note.replace(old, new)
    return note


def _json_payload(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)


def _infer_location(text: str, url: str = "") -> str:
    lower = text.lower()
    if "tokyo" in lower or "東京" in text:
        return "Tokyo, Japan"
    if has_japan_context(text, [url]):
        return "Japan"
    return ""


def _infer_skills(text: str) -> str:
    skills = []
    for token in ["Python", "TypeScript", "JavaScript", "Go", "Java", "C++", "React", "SQL", "AWS", "Kubernetes", "LLM", "RAG", "Machine Learning"]:
        if token.lower() in text.lower():
            skills.append(token)
    return ", ".join(skills)


def _best_apply_link(page: FetchedPage) -> str:
    for link in page.links:
        haystack = f"{link.url} {link.text}".lower()
        if any(token in haystack for token in ["apply", "entry", "応募", "エントリー"]):
            return link.url
    return ""


def _focused_page_text(page: FetchedPage) -> str:
    text = page.text or ""
    markers = [
        "ホーム 採用情報 新卒採用",
        "ホーム 採用情報",
        "INTERNSHIP",
        "インターンシップ情報",
        "応募受付期間",
        "募集期間",
        "開催期間",
    ]
    candidates = [text.find(marker) for marker in markers if text.find(marker) >= 0]
    if candidates:
        start = min(candidates)
        return text[start:]
    return text


def _looks_business_only_internship(title: str, text: str) -> bool:
    title_only = title or ""
    business_title_terms = ["consulting", "コンサルティング", "経営戦略", "business", "ビジネス", "sales", "営業", "marketing", "マーケティング"]
    strong_title_tech = [
        "ITソリューション",
        "IT SOLUTION",
        "DX",
        "AI",
        "セキュリティ",
        "security",
        "エンジニア",
        "engineer",
        "software",
        "データ",
        "machine learning",
        "tech camp",
        "夏の陣",
    ]
    if contains_any(title_only, business_title_terms) and not contains_any(title_only, strong_title_tech):
        return True
    if not contains_any(text, ["ビジネス職", "business"]):
        return False
    strong_tech = [
        "エンジニア職",
        "エンジニア新卒採用",
        "engineering",
        "engineer",
        "tech camp",
        "夏の陣",
        "ITソリューション",
        "DX",
        "AI・DX",
        "セキュリティ",
        "データサイエンス",
        "machine learning",
        "software",
    ]
    return not contains_any(f"{title} {text[:2200]}", strong_tech)


def _digest_classification_is_decisive(classification: PageClassification, digest: PageDigest) -> bool:
    if classification.page_type == "no_openings" and digest.closed_signals and not digest.open_signals:
        return True
    if classification.page_type in {"job_detail", "job_list", "internship_program", "new_grad_page"} and classification.confidence >= 0.68:
        return bool(digest.high_signal_blocks or digest.candidate_links or digest.open_signals)
    if classification.page_type == "login_required":
        return False
    return False


def _has_decisive_digest_frontier(links: list[SelectedLink]) -> bool:
    if not links:
        return False
    high = [link for link in links if link.score >= 0.55]
    if not high:
        return False
    return any(
        contains_any(
            link.url + " " + link.reason,
            [
                "internship",
                "internships",
                "インターン",
                "open positions",
                "jobs",
                "/contents/internship/",
                "/graduates/event/",
                "/graduates/internship/",
                "it solution",
                "dx expert",
                "security",
                "tech camp",
                "夏の陣",
            ],
        )
        for link in high
    )


def _title_from_digest_block(block: PageBlock, page: FetchedPage) -> str:
    heading = _clean_program_title(block.heading)
    if heading and not _is_generic_digest_heading(heading):
        return heading
    text = clean_text(block.text, 900)
    patterns = [
        r"Rakuten\s+TECH\s+Camp",
        r"夏の陣",
        r"IT\s*SOLUTION\s*/?\s*DX\s*EXPERT",
        r"IT\s*SOLUTION",
        r"DX\s*EXPERT",
        r"SECURITY",
        r"ITソリューションコース",
        r"DXエキスパートコース",
        r"セキュリティコース",
        r"[A-Za-z0-9/&+ .-]{2,50}\s+Internship",
        r"[A-Za-z0-9/&+ .-]{2,50}\s+Intern",
        r"[^\s。]{2,40}インターンシップ",
        r"[^\s。]{2,40}コース",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            return _clean_program_title(match.group(0))
    if page.title:
        return _compact_title(page.title)
    return ""


def _clean_program_title(title: str) -> str:
    title = clean_text(title, 120).strip(" -｜|")
    title = re.sub(r"\s*VIEW MORE\s*$", "", title, flags=re.I).strip()
    title = re.sub(r"\s*詳細はこちら\s*$", "", title).strip()
    return title[:120]


def _is_generic_digest_heading(heading: str) -> bool:
    normalized = heading.strip().lower()
    generic = {
        "faq",
        "よくある質問",
        "募集要項",
        "応募方法",
        "注意事項",
        "interview",
        "インターンシップ情報",
        "internship",
        "new graduate recruitment at mercari",
    }
    if normalized in generic:
        return True
    return contains_any(heading, ["technical test", "coding test", "faq", "注意事項", "応募方法"])


def _best_source_link_for_block(block: PageBlock, fallback_url: str) -> str:
    for link in block.links:
        haystack = f"{link.url} {link.text}"
        if contains_any(
            haystack,
            [
                "/contents/internship/",
                "/graduates/event/",
                "/graduates/internship/",
                "/jobs/",
                "/job/",
                "詳細",
                "view more",
                "open positions",
            ],
        ):
            return link.url
    return fallback_url


def _best_apply_link_from_links(links) -> str:
    for link in links:
        haystack = f"{link.url} {link.text}".lower()
        if any(token in haystack for token in ["apply", "entry", "応募", "エントリー", "open positions"]):
            return link.url
    return ""


def _infer_deadline(text: str) -> str:
    patterns = [
        r"\d{4}\.\d{1,2}\.\d{1,2}[^。,\n]{0,40}(?:締切|まで)",
        r"\d{4}/\d{1,2}/\d{1,2}[^。,\n]{0,40}(?:締切|まで)",
        r"(?:deadline|締切)[:： ]{0,4}[A-Za-z0-9./年月日（）() -]{4,60}",
        r"応募受付期間[^。]{0,80}",
        r"募集期間[^。]{0,80}",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.I)
        if match:
            return clean_text(match.group(0), 120)
    return ""


def _dedupe_job_openings(jobs: list[JobOpening]) -> list[JobOpening]:
    seen: set[str] = set()
    unique: list[JobOpening] = []
    for job in jobs:
        key = "|".join([job.company.lower(), job.title.lower(), normalize_url(job.source_url or "").lower()])
        if key in seen:
            continue
        seen.add(key)
        unique.append(job)
    return unique


def _looks_like_internship_index(page: FetchedPage, text: str) -> bool:
    url_lower = page.final_url.lower()
    is_cohort_root = bool(re.search(r"/recruit/\d{4}/?$", url_lower))
    is_internship_parent = bool(re.search(r"/recruit/\d{4}/contents/internship/?$", url_lower))
    if (is_cohort_root or is_internship_parent) and contains_any(
        text,
        ["2028年卒", "2028卒", "インターンシップ情報", "応募受付", "view more", "it solution", "dx expert", "security"],
    ):
        return True
    return _looks_like_mixed_engineer_internship_index(page, text)


def _looks_like_mixed_engineer_internship_index(page: FetchedPage, text: str) -> bool:
    url_lower = page.final_url.lower().rstrip("/")
    link_text = " ".join(f"{link.url} {link.text}" for link in page.links)
    haystack = f"{text} {link_text}"
    is_engineer_recruiting_page = (
        "/graduates/recruit_engineer" in url_lower
        or "/newgraduate/recruit_engineer" in url_lower
        or contains_any(haystack, ["エンジニア新卒採用", "エンジニア職 の募集ページ", "エンジニア職の募集ページ"])
    )
    if not is_engineer_recruiting_page:
        return False
    has_current_internship_block = contains_any(
        haystack,
        [
            "2028年入社向け",
            "2028卒",
            "夏のインターンシップ",
            "短期インターンシップ",
            "長期インターンシップ",
            "インターンシップを2種類",
            "募集期間",
            "エントリーはこちら",
        ],
    )
    has_detail_link_signal = contains_any(
        haystack,
        [
            "/graduates/event/",
            "/graduates/internship/",
            "詳細はこちら",
            "view more",
            "rakuten tech camp",
            "tech camp",
            "夏の陣",
        ],
    )
    has_mixed_history_signal = contains_any(haystack, ["過去募集", "2027年入社向け", "募集終了"])
    return has_current_internship_block and (has_detail_link_signal or has_mixed_history_signal)


def _guard_page_classification(page: FetchedPage, classification: PageClassification) -> PageClassification:
    focused_text = _focused_page_text(page)
    text = f"{page.title} {page.final_url} {focused_text}"
    if _looks_like_internship_index(page, text) and (
        classification.page_type in {"job_detail", "internship_program", "no_openings", "unknown"}
        or classification.recommended_action != "select_next_links"
    ):
        return PageClassification(
            page_type="internship_program",
            has_target_info=True,
            should_continue=True,
            confidence=max(classification.confidence, 0.74),
            evidence_text=classification.evidence_text or clean_text(focused_text or page.text, 240),
            recommended_action="select_next_links",
        )
    return classification


def _deterministic_queries(company: str) -> list[str]:
    years = _target_graduation_years()
    primary, secondary, tertiary = years[0], years[1], years[2]
    return _dedupe_queries(
        [
            f"{company} 採用 インターンシップ エンジニア",
            f"{company} {primary}卒 インターンシップ エンジニア",
            f"{company} {primary}年卒 インターンシップ 技術職",
            f"{company} {secondary}卒 インターンシップ エンジニア",
            f"{company} {tertiary}卒 インターンシップ エンジニア",
            f"{company} 新卒採用 インターンシップ 技術職",
            f"{company} 採用サイト インターンシップ エンジニア",
            f"{company} 長期インターン エンジニア",
            f"{company} 機械学習 インターンシップ 採用",
            f"{company} AI エンジニア インターンシップ 採用",
            f"{company} {primary}卒 夏 インターン エンジニア",
        ]
    )


def _target_graduation_years(base_year: int | None = None) -> list[int]:
    year = base_year or datetime.now(tz=UTC).year
    return [year + 2, year + 1, year + 3]


def _japanese_recruiting_queries(queries: list[str]) -> list[str]:
    japanese_recruiting_terms = [
        "採用",
        "新卒",
        "インターン",
        "インターンシップ",
        "エンジニア",
        "技術職",
        "機械学習",
        "長期インターン",
        "2027卒",
        "2028卒",
        "2029卒",
        "2027年卒",
        "2028年卒",
        "2029年卒",
    ]
    return [query for query in _dedupe_queries(queries) if contains_any(query, japanese_recruiting_terms)]


def _dedupe_queries(queries: list[str]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for query in queries:
        key = query.lower().strip()
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(query.strip())
    return unique


def _merge_candidates(primary: list[SourceCandidate], secondary: list[SourceCandidate]) -> list[SourceCandidate]:
    by_url: dict[str, SourceCandidate] = {}
    for candidate in [*primary, *secondary]:
        key = candidate.url.rstrip("/")
        current = by_url.get(key)
        if current is None or candidate.confidence > current.confidence:
            by_url[key] = candidate
    return sorted(by_url.values(), key=lambda item: item.confidence, reverse=True)


def _merge_selected_links(primary: list[SelectedLink], secondary: list[SelectedLink], limit: int) -> list[SelectedLink]:
    by_url: dict[str, SelectedLink] = {}
    for link in [*primary, *secondary]:
        key = link.url.rstrip("/")
        current = by_url.get(key)
        if current is None or link.score > current.score:
            by_url[key] = link
    return sorted(by_url.values(), key=lambda item: item.score, reverse=True)[:limit]


def _selected_from_digest(digest: PageDigest, limit: int) -> list[SelectedLink]:
    selected = [
        SelectedLink(url=link.url, score=link.score, reason="Digest evidence score: " + ", ".join(link.reasons[:4]))
        for link in digest.candidate_links
        if link.accepted
    ]
    return sorted(selected, key=lambda item: item.score, reverse=True)[:limit]


def _digest_payload(digest: PageDigest) -> dict[str, Any]:
    return {
        "url": digest.final_url,
        "title": digest.title,
        "rendered": digest.rendered,
        "render_method": digest.render_method,
        "high_signal_blocks": [
            {
                "heading": block.heading,
                "text": block.text,
                "score": block.score,
                "reasons": block.reasons,
                "links": [link.model_dump() for link in block.links[:8]],
            }
            for block in digest.high_signal_blocks
        ],
        "candidate_links": [link.model_dump() for link in digest.candidate_links],
        "candidate_actions": [action.model_dump() for action in digest.candidate_actions],
        "open_signals": digest.open_signals,
        "closed_signals": digest.closed_signals,
        "uncertainties": digest.uncertainties,
        "network_json_candidates": digest.network_json_candidates[:4],
    }


def _digest_as_page(page: FetchedPage, digest: PageDigest) -> FetchedPage:
    text = " ".join(
        [
            page.title,
            digest.compact_text(9000),
            " ".join(digest.open_signals),
            " ".join(digest.closed_signals),
        ]
    )
    links = [ExtractedLink(url=link.url, text=link.text or link.context[:120]) for link in digest.candidate_links]
    return FetchedPage(
        url=page.url,
        final_url=page.final_url,
        status=page.status,
        http_status=page.http_status,
        title=page.title,
        text=text,
        html=page.html,
        links=links,
        error=page.error,
        rendered=page.rendered,
        render_method=page.render_method,
    )


def _coerce_page_classification(payload: dict[str, Any]) -> PageClassification:
    allowed_actions = {"extract_jobs", "select_next_links", "stop_this_branch", "mark_no_openings", "manual_review"}
    page_type = _coerce_page_type(str(payload.get("page_type", "")).strip())
    action = str(payload.get("recommended_action", "")).strip()
    if action not in allowed_actions:
        for part in action.replace(",", "|").split("|"):
            part = part.strip()
            if part in allowed_actions:
                action = part
                break
    if action not in allowed_actions:
        action = "extract_jobs" if page_type in {"job_detail", "job_list", "internship_program"} else "select_next_links"
    payload = {**payload, "page_type": page_type, "recommended_action": action}
    return PageClassification.model_validate(payload)


def _coerce_page_type(page_type: str) -> str:
    allowed = {
        "official_recruiting_home",
        "job_list",
        "job_detail",
        "internship_program",
        "event_or_seminar",
        "new_grad_page",
        "no_openings",
        "login_required",
        "external_ats_redirect",
        "irrelevant",
        "unknown",
    }
    if page_type in allowed:
        return page_type
    aliases = {
        "job_posting": "job_detail",
        "job_page": "job_detail",
        "opening": "job_detail",
        "position": "job_detail",
        "job": "job_detail",
        "jobs": "job_list",
        "positions": "job_list",
        "career_home": "official_recruiting_home",
        "careers_home": "official_recruiting_home",
        "recruiting_home": "official_recruiting_home",
        "internship": "internship_program",
        "internship_index": "internship_program",
        "event": "event_or_seminar",
        "seminar": "event_or_seminar",
        "new_grad": "new_grad_page",
        "new_graduate": "new_grad_page",
        "closed": "no_openings",
        "not_found": "irrelevant",
    }
    return aliases.get(page_type.lower(), "unknown")
