from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


CrawlCandidateStatus = Literal["pending", "visited", "irrelevant", "failed", "job_found", "no_opening"]
PageType = Literal[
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
]
RecommendedAction = Literal["extract_jobs", "select_next_links", "stop_this_branch", "mark_no_openings", "manual_review"]
OutcomeStatus = Literal[
    "found_openings",
    "strong_no_opening",
    "uncertain_need_retry",
    "technical_incomplete",
    "recruiting_page_found_need_detail_retry",
    "manual_review_needed",
    "blocked_or_login_required",
    "no_openings_found",
    "recruiting_page_found_but_no_specific_openings",
    "login_required",
    "blocked",
    "unknown",
    "error",
]
JobStatus = Literal["open", "closed", "unknown"]
JobCategory = Literal["SE", "MLE", "Agent", "Other"]


class SearchQueryPlan(BaseModel):
    company_query: str
    queries: list[str] = Field(default_factory=list)


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str = ""
    provider: str = ""


class SourceCandidate(BaseModel):
    url: str
    title: str = ""
    snippet: str = ""
    source_type: Literal["official_recruiting_page", "official_company_page", "mainstream_job_site", "unknown"] = "unknown"
    confidence: float = 0.0
    reason: str = ""


class ResolveOutcome(BaseModel):
    company_query: str
    canonical_company: str
    status: Literal["needs_confirmation", "already_confirmed", "no_candidates", "error"]
    queries: list[str] = Field(default_factory=list)
    candidates: list[SourceCandidate] = Field(default_factory=list)
    confirmed_start_url: str | None = None
    session_id: int | None = None
    notes: list[str] = Field(default_factory=list)


class CrawlCandidate(BaseModel):
    url: str
    parent_url: str | None = None
    link_text: str = ""
    depth: int = 0
    priority: float = 0.0
    reason: str = ""
    status: CrawlCandidateStatus = "pending"


class ExtractedLink(BaseModel):
    url: str
    text: str = ""


class PageBlock(BaseModel):
    block_id: str
    heading: str = ""
    text: str = ""
    links: list[ExtractedLink] = Field(default_factory=list)
    score: float = 0.0
    reasons: list[str] = Field(default_factory=list)
    noise: bool = False


class DigestLink(BaseModel):
    url: str
    text: str = ""
    context: str = ""
    score: float = 0.0
    reasons: list[str] = Field(default_factory=list)
    accepted: bool = True


class CandidateAction(BaseModel):
    text: str = ""
    selector: str = ""
    role: str = ""
    score: float = 0.0
    reasons: list[str] = Field(default_factory=list)


class PageDigest(BaseModel):
    url: str
    final_url: str
    title: str = ""
    rendered: bool = False
    render_method: str = "httpx"
    page_text_chars: int = 0
    high_signal_blocks: list[PageBlock] = Field(default_factory=list)
    candidate_links: list[DigestLink] = Field(default_factory=list)
    candidate_actions: list[CandidateAction] = Field(default_factory=list)
    open_signals: list[str] = Field(default_factory=list)
    closed_signals: list[str] = Field(default_factory=list)
    noise_removed: list[str] = Field(default_factory=list)
    network_json_candidates: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)

    def compact_text(self, max_chars: int = 8000) -> str:
        parts: list[str] = []
        for block in self.high_signal_blocks:
            heading = f"{block.heading} " if block.heading else ""
            parts.append(f"{heading}{block.text}")
        return " ".join(parts)[:max_chars]


class FetchedPage(BaseModel):
    url: str
    final_url: str
    status: Literal["ok", "fetch_failed", "blocked", "login_required"] = "ok"
    http_status: int = 0
    title: str = ""
    text: str = ""
    html: str = ""
    links: list[ExtractedLink] = Field(default_factory=list)
    error: str = ""
    rendered: bool = False
    render_method: str = "httpx"


class EvidenceItem(BaseModel):
    url: str
    text: str
    kind: str = "page"


class PageClassification(BaseModel):
    page_type: PageType = "unknown"
    has_target_info: bool = False
    should_continue: bool = True
    confidence: float = 0.0
    evidence_text: str = ""
    recommended_action: RecommendedAction = "select_next_links"


class SelectedLink(BaseModel):
    url: str
    score: float
    reason: str = ""


class JobOpening(BaseModel):
    company: str
    title: str
    location: str = ""
    category: JobCategory = "Other"
    tags: list[str] = Field(default_factory=list)
    status: JobStatus = "unknown"
    source_url: str
    apply_url: str = ""
    summary: str = ""
    skills_requirements: str = ""
    deadline: str = ""
    evidence_text: str = ""
    confidence: float = 0.0


class PageVisitTrace(BaseModel):
    url: str
    final_url: str = ""
    parent_url: str | None = None
    depth: int = 0
    priority: float = 0.0
    fetch_status: str = ""
    http_status: int = 0
    page_type: str = ""
    recommended_action: str = ""
    should_continue: bool = False
    confidence: float = 0.0
    evidence_text: str = ""
    error: str = ""


class LinkDecisionTrace(BaseModel):
    from_url: str
    to_url: str
    link_text: str = ""
    score: float = 0.0
    accepted: bool = False
    reason: str = ""
    depth: int = 0


class DigestTrace(BaseModel):
    url: str
    rendered: bool = False
    render_method: str = "httpx"
    block_count: int = 0
    link_count: int = 0
    action_count: int = 0
    top_blocks_json: str = ""
    top_links_json: str = ""
    open_signals_json: str = ""
    closed_signals_json: str = ""
    noise_removed_json: str = ""
    uncertainties_json: str = ""


class FrontierEventTrace(BaseModel):
    from_url: str = ""
    to_url: str = ""
    link_text: str = ""
    priority: float = 0.0
    accepted: bool = False
    reason: str = ""
    event_type: str = "candidate"
    depth: int = 0


class RetryAttemptTrace(BaseModel):
    attempt: int
    trigger: str
    action: str
    reason: str = ""
    queued_urls: list[str] = Field(default_factory=list)


class JobCandidateTrace(BaseModel):
    source_url: str
    title: str = ""
    category: str = ""
    status: str = ""
    accepted: bool = False
    rejection_reasons: list[str] = Field(default_factory=list)
    evidence_text: str = ""
    confidence: float = 0.0


class RunDebugReport(BaseModel):
    why_no_jobs: str = ""
    page_visits: list[PageVisitTrace] = Field(default_factory=list)
    link_decisions: list[LinkDecisionTrace] = Field(default_factory=list)
    job_candidates: list[JobCandidateTrace] = Field(default_factory=list)
    digests: list[DigestTrace] = Field(default_factory=list)
    frontier_events: list[FrontierEventTrace] = Field(default_factory=list)
    retry_attempts: list[RetryAttemptTrace] = Field(default_factory=list)
    open_signals: list[str] = Field(default_factory=list)
    close_signals: list[str] = Field(default_factory=list)
    frontier_left: list[CrawlCandidate] = Field(default_factory=list)
    checked_urls: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    verifier_notes: list[str] = Field(default_factory=list)
    termination_reason: str = ""


class SearchOutcome(BaseModel):
    company: str
    status: OutcomeStatus
    confirmed_start_url: str | None = None
    checked_urls: list[str] = Field(default_factory=list)
    jobs: list[JobOpening] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    frontier: list[CrawlCandidate] = Field(default_factory=list)
    confidence: float = 0.0
    errors: list[str] = Field(default_factory=list)
    debug_report: RunDebugReport = Field(default_factory=RunDebugReport)


class PipelineStatus(BaseModel):
    name: str = "search-assisted-frontier-agent"
    architecture: str = "Search API + human confirmation + bounded priority frontier + LLM structured decisions + evidence verifier + debug reporter"
    llm_model: str
    llm_base_url: str
    search_provider: str
    stages: list[str]
    limits: dict[str, int | float]
