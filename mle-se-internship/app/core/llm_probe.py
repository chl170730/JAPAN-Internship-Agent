from __future__ import annotations

from typing import Literal

from app.core.config import Settings, get_settings
from app.core.decision import DecisionEngine
from app.core.fetcher import PageFetcher
from app.core.llm import LocalLLM, api_llm
from app.core.models import FetchedPage, JobOpening
from app.core.verifier import EvidenceVerifier


ProbeProvider = Literal["local", "api"]


async def probe_url(
    company: str,
    url: str,
    providers: list[ProbeProvider] | None = None,
    settings: Settings | None = None,
) -> dict[str, object]:
    settings = settings or get_settings()
    providers = providers or ["local", "api"]
    fetcher = PageFetcher(settings)
    page = await fetcher.fetch(url)
    result = {
        "company": company,
        "url": url,
        "page": _page_summary(page),
        "providers": {},
    }
    for provider in providers:
        result["providers"][provider] = await _probe_provider(company, page, provider, settings)
    result["comparison"] = _compare_provider_results(result["providers"])
    return result


async def _probe_provider(company: str, page: FetchedPage, provider: ProbeProvider, settings: Settings) -> dict[str, object]:
    if provider == "api" and not (settings.api_llm_base_url and settings.api_llm_model):
        return {
            "configured": False,
            "error": "API_LLM_BASE_URL and API_LLM_MODEL are required for API probe. API_LLM_API_KEY is required for providers such as OpenAI.",
        }
    llm = LocalLLM(settings) if provider == "local" else api_llm(settings)
    engine = DecisionEngine(settings=settings, llm=llm)
    verifier = EvidenceVerifier()

    classification = await engine.classify_page(company, page)
    selected_links = await engine.select_links(company, page, page.links)
    extracted_jobs = await engine.extract_jobs(company, page)
    verified_jobs = []
    for job in extracted_jobs:
        verification = verifier.verify(job, page, page.final_url)
        verified_jobs.append(
            {
                "accepted": verification.accepted,
                "reasons": verification.reasons,
                "job": _job_summary(verification.job),
            }
        )
    return {
        "configured": True,
        "llm": llm.status(),
        "llm_diagnostics": llm.diagnostics(),
        "llm_diagnostics_history": engine.llm_diagnostics_history,
        "llm_notes": engine.notes,
        "llm_disabled": engine.llm_disabled,
        "classification": classification.model_dump(),
        "selected_links": [item.model_dump() for item in selected_links[:15]],
        "extracted_jobs": [_job_summary(job) for job in extracted_jobs],
        "verified_jobs": verified_jobs,
        "diagnosis": _diagnose_probe(page, selected_links, extracted_jobs, verified_jobs, engine.notes),
    }


def _page_summary(page: FetchedPage) -> dict[str, object]:
    return {
        "fetch_status": page.status,
        "http_status": page.http_status,
        "final_url": page.final_url,
        "title": page.title,
        "text_chars": len(page.text or ""),
        "link_count": len(page.links),
        "links_sample": [item.model_dump() for item in page.links[:20]],
        "error": page.error,
    }


def _job_summary(job: JobOpening) -> dict[str, object]:
    return {
        "company": job.company,
        "title": job.title,
        "location": job.location,
        "category": job.category,
        "tags": job.tags,
        "status": job.status,
        "source_url": job.source_url,
        "apply_url": job.apply_url,
        "summary": job.summary,
        "skills_requirements": job.skills_requirements,
        "deadline": job.deadline,
        "confidence": job.confidence,
        "evidence_text": job.evidence_text[:500],
    }


def _diagnose_probe(page: FetchedPage, selected_links, extracted_jobs, verified_jobs, notes: list[str]) -> str:
    if page.status != "ok":
        return "Page fetch failed or was blocked; this is crawler/network access, not base-model ability."
    if not page.links:
        return "Fetched page has no extracted links; inspect crawler/link extraction before blaming the model."
    if notes:
        return "LLM call produced notes/fallbacks; inspect llm_notes to see whether the model or schema failed."
    if any(item.get("accepted") for item in verified_jobs):
        return "Model extracted at least one verifier-accepted job from this single page."
    if extracted_jobs:
        return "Model extracted candidates, but verifier rejected them; inspect verifier reasons and evidence quality."
    if selected_links:
        return "Model selected links but did not extract jobs from this page; run the crawler or probe selected detail URLs."
    return "Model did not select useful links or extract jobs; compare against another provider to isolate model capability."


def _compare_provider_results(provider_results: dict[str, object]) -> dict[str, object]:
    local = provider_results.get("local")
    api = provider_results.get("api")
    if not isinstance(local, dict) or not isinstance(api, dict) or not api.get("configured"):
        return {"status": "not_comparable", "reason": "Both local and configured API results are required."}

    local_links = _selected_url_set(local)
    api_links = _selected_url_set(api)
    local_jobs = _job_title_set(local)
    api_jobs = _job_title_set(api)
    if api_jobs and not local_jobs:
        status = "api_stronger_on_extraction"
    elif api_links and not local_links:
        status = "api_stronger_on_link_selection"
    elif local_jobs == api_jobs and local_links == api_links:
        status = "similar"
    else:
        status = "different_decisions"
    return {
        "status": status,
        "local_selected_only": sorted(local_links - api_links),
        "api_selected_only": sorted(api_links - local_links),
        "local_jobs_only": sorted(local_jobs - api_jobs),
        "api_jobs_only": sorted(api_jobs - local_jobs),
    }


def _selected_url_set(result: dict[str, object]) -> set[str]:
    return {str(item.get("url")) for item in result.get("selected_links", []) if isinstance(item, dict) and item.get("url")}


def _job_title_set(result: dict[str, object]) -> set[str]:
    return {str(item.get("title")) for item in result.get("extracted_jobs", []) if isinstance(item, dict) and item.get("title")}
