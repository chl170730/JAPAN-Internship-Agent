from __future__ import annotations

from typing import Any

from app.core.config import Settings, get_settings
from app.core.llm import LLMUnavailable, LocalLLM
from app.core.models import (
    ExtractedLink,
    FetchedPage,
    JobOpening,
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
from app.core.url_rules import looks_like_job_board_noise, looks_like_recruiting_url


JSON_ONLY = "Return strict JSON only. No markdown, no commentary."


class DecisionEngine:
    def __init__(self, settings: Settings | None = None, llm: LocalLLM | None = None) -> None:
        self.settings = settings or get_settings()
        self.llm = llm or LocalLLM(self.settings)
        self.notes: list[str] = []
        self.llm_disabled = False

    async def generate_queries(self, company: str) -> SearchQueryPlan:
        system = f"""{JSON_ONLY}
You generate web search queries for finding official Japan recruiting pages and internship pages.
The target jobs are SE, MLE, and AI agent/LLM product engineering internships in Japan.
Schema: {{"queries": ["..."]}}"""
        user = f"Company query: {company}\nGenerate 6 diverse English/Japanese queries."
        try:
            payload = await self._json_chat(system, user)
            queries = [str(item) for item in payload.get("queries", []) if str(item).strip()]
            if queries:
                return SearchQueryPlan(company_query=company, queries=_dedupe_queries([*queries, *_deterministic_queries(company)])[:10])
        except Exception as exc:
            self._note_or_raise(f"LLM query generation unavailable; using deterministic queries: {exc}")
        return SearchQueryPlan(company_query=company, queries=_deterministic_queries(company))

    async def rank_search_results(self, company: str, results: list[SearchResult]) -> list[SourceCandidate]:
        fallback = self._rank_search_results_fallback(results)
        system = f"""{JSON_ONLY}
Rank search results as source URLs for a Japan internship crawler.
Prefer official company recruiting/careers pages and mainstream ATS/job pages.
Reject blogs, reviews, random articles, salary sites, and unrelated companies.
Schema: {{"candidates":[{{"url":"...","title":"...","snippet":"...","source_type":"official_recruiting_page|official_company_page|mainstream_job_site|unknown","confidence":0.0,"reason":"..."}}]}}"""
        user = {"company": company, "results": [item.model_dump() for item in results[:20]]}
        try:
            payload = await self._json_chat(system, str(user))
            candidates = [SourceCandidate.model_validate(item) for item in payload.get("candidates", [])]
            candidates = [item for item in candidates if not looks_like_job_board_noise(item.url, item.title, item.snippet)]
            if candidates:
                return _merge_candidates(candidates, fallback)[:8]
        except Exception as exc:
            self._note_or_raise(f"LLM search ranking unavailable; using deterministic ranking: {exc}")
        return fallback

    async def classify_page(self, company: str, page: FetchedPage) -> PageClassification:
        preview = clean_text(page.text, 7000)
        system = f"""{JSON_ONLY}
Classify one crawled page for a Japan SE/MLE/Agent internship search.
Schema: {{"page_type":"official_recruiting_home|job_list|job_detail|internship_program|event_or_seminar|new_grad_page|no_openings|login_required|external_ats_redirect|irrelevant|unknown","has_target_info":true,"should_continue":true,"confidence":0.0,"evidence_text":"short quote/paraphrase","recommended_action":"extract_jobs|select_next_links|stop_this_branch|mark_no_openings|manual_review"}}"""
        user = f"Company: {company}\nURL: {page.final_url}\nTitle: {page.title}\nText preview:\n{preview}"
        try:
            payload = await self._json_chat(system, user)
            return _coerce_page_classification(payload)
        except Exception as exc:
            self._note_or_raise(f"LLM page classification unavailable; using deterministic classification: {exc}")
            return self._classify_page_fallback(page)

    async def select_links(self, company: str, page: FetchedPage, links: list[ExtractedLink]) -> list[SelectedLink]:
        candidates = links[:80]
        system = f"""{JSON_ONLY}
Select which links should be visited next by a bounded recruiting crawler.
Score links likely to contain Japan internships, engineer internships, jobs, new-grad technical programs, or official ATS pages.
Do not select unrelated news/blog/review/salary pages.
Schema: {{"selected_links":[{{"url":"...","score":0.0,"reason":"..."}}]}}"""
        user = {
            "company": company,
            "current_url": page.final_url,
            "title": page.title,
            "text_preview": clean_text(page.text, 1800),
            "links": [item.model_dump() for item in candidates],
        }
        try:
            payload = await self._json_chat(system, str(user))
            selected = [SelectedLink.model_validate(item) for item in payload.get("selected_links", [])]
            selected = [item for item in selected if item.score >= self.settings.min_link_score]
            if selected:
                return sorted(selected, key=lambda item: item.score, reverse=True)[: self.settings.max_links_per_page]
        except Exception as exc:
            self._note_or_raise(f"LLM link selection unavailable; using deterministic link scoring: {exc}")
        return self._select_links_fallback(links)

    async def extract_jobs(self, company: str, page: FetchedPage) -> list[JobOpening]:
        preview = clean_text(page.text, 10000)
        system = f"""{JSON_ONLY}
Extract only evidence-backed Japan internship openings for SE, MLE, or AI Agent/LLM product engineering.
Do not invent jobs. If the page only describes a past/closed program, return [].
A job can be open only when the page has apply/entry/recruiting evidence and no closed/expired signal.
Schema: {{"jobs":[{{"company":"...","title":"...","location":"...","category":"SE|MLE|Agent|Other","tags":["..."],"status":"open|closed|unknown","source_url":"...","apply_url":"...","summary":"...","skills_requirements":"...","deadline":"...","evidence_text":"...","confidence":0.0}}]}}"""
        user = f"Company: {company}\nURL: {page.final_url}\nTitle: {page.title}\nText:\n{preview}"
        try:
            payload = await self._json_chat(system, user)
            jobs = [JobOpening.model_validate(item) for item in payload.get("jobs", [])]
            jobs = [self._normalize_job(company, page, job) for job in jobs if self._job_is_plausible(job, page)]
            if jobs:
                return jobs
        except Exception as exc:
            self._note_or_raise(f"LLM job extraction unavailable; using deterministic extraction: {exc}")
        return self._extract_jobs_fallback(company, page)

    def _rank_search_results_fallback(self, results: list[SearchResult]) -> list[SourceCandidate]:
        candidates: list[SourceCandidate] = []
        for result in results:
            if looks_like_job_board_noise(result.url, result.title, result.snippet):
                continue
            score = 0.15
            if looks_like_recruiting_url(result.url, result.title, result.snippet):
                score += 0.45
            if contains_any(f"{result.url} {result.title} {result.snippet}", ["official", "採用", "careers", "recruit"]):
                score += 0.25
            if contains_any(f"{result.url} {result.title} {result.snippet}", INTERNSHIP_TERMS):
                score += 0.15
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
        text = f"{page.title} {page.final_url} {focused_text}"
        evidence = clean_text(focused_text or page.text, 240)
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
        text = f"{page.title} {focused_text}"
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

    def _note_or_raise(self, note: str) -> None:
        self.llm_disabled = True
        if self.settings.llm_required:
            raise LLMUnavailable(note)
        self.notes.append(note)

    async def _json_chat(self, system: str, user: str) -> dict[str, Any]:
        if self.llm_disabled and not self.settings.llm_required:
            raise LLMUnavailable("LLM disabled after a previous failed call in this pipeline run")
        return await self.llm.json_chat(system, user)


def _compact_title(title: str) -> str:
    title = (title or "").strip()
    for sep in ["|", "｜", "-", "–"]:
        if sep in title:
            title = title.split(sep)[0].strip()
    return title[:120]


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


def _deterministic_queries(company: str) -> list[str]:
    return [
        f"{company} Japan internship software engineer careers",
        f"{company} インターンシップ エンジニア 採用",
        f"{company} 新卒 エンジニア インターン",
        f"{company} 採用 情報 インターン",
        f"{company} machine learning internship Japan",
        f"{company} AI engineer internship Japan",
        f"{company} careers Japan intern",
    ]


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


def _coerce_page_classification(payload: dict[str, Any]) -> PageClassification:
    allowed_actions = {"extract_jobs", "select_next_links", "stop_this_branch", "mark_no_openings", "manual_review"}
    action = str(payload.get("recommended_action", "")).strip()
    if action not in allowed_actions:
        for part in action.replace(",", "|").split("|"):
            part = part.strip()
            if part in allowed_actions:
                action = part
                break
    if action not in allowed_actions:
        page_type = str(payload.get("page_type", "unknown"))
        action = "extract_jobs" if page_type in {"job_detail", "job_list", "internship_program"} else "select_next_links"
    payload = {**payload, "recommended_action": action}
    return PageClassification.model_validate(payload)
