from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Literal

from app.core.config import Settings, get_settings
from app.core.decision import DecisionEngine
from app.core.llm import LocalLLM, api_llm
from app.core.models import FetchedPage, JobOpening
from app.core.verifier import EvidenceVerifier


FixtureProvider = Literal["local", "api"]

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "config" / "fixtures"
FIXTURE_ALIASES = {
    "rakuten": "rakuten_recruit_engineer.json",
    "rakuten_recruit_engineer": "rakuten_recruit_engineer.json",
    "rakuten-tech-camp-detail": "rakuten_tech_camp_detail.json",
    "rakuten_tech_camp_detail": "rakuten_tech_camp_detail.json",
}


def load_page_fixture(name_or_path: str) -> dict[str, object]:
    path = Path(name_or_path)
    if not path.exists():
        filename = FIXTURE_ALIASES.get(name_or_path, name_or_path)
        if not filename.endswith(".json"):
            filename = f"{filename}.json"
        path = FIXTURE_DIR / filename
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["_path"] = str(path)
    return payload


async def probe_fixture(
    fixture_name: str,
    provider: FixtureProvider = "local",
    settings: Settings | None = None,
    *,
    strict_json: bool = True,
) -> dict[str, object]:
    settings = settings or get_settings()
    fixture = load_page_fixture(fixture_name)
    page = FetchedPage.model_validate(fixture["page"])
    company = str(fixture.get("company") or "Company")
    expected = fixture.get("expected") if isinstance(fixture.get("expected"), dict) else {}
    active_settings = replace(settings, decision_llm_provider=provider, llm_required=True)

    if provider == "api" and not (active_settings.api_llm_base_url and active_settings.api_llm_model and active_settings.api_llm_api_key):
        return _base_result(fixture, page, provider) | {
            "configured": False,
            "format_contract": {
                "passed": False,
                "failures": ["API_LLM_BASE_URL, API_LLM_MODEL, and API_LLM_API_KEY are required."],
            },
        }

    llm = LocalLLM(active_settings) if provider == "local" else api_llm(active_settings)
    engine = DecisionEngine(settings=active_settings, llm=llm)
    verifier = EvidenceVerifier()
    result = _base_result(fixture, page, provider) | {
        "configured": True,
        "llm": llm.status(),
    }

    try:
        classification = await engine.classify_page(company, page)
        selected_links = await engine.select_links(company, page, page.links)
        extracted_jobs = await engine.extract_jobs(company, page)
        verified_jobs = [verifier.verify(job, page, page.final_url) for job in extracted_jobs]
    except Exception as exc:
        diagnostics_history = engine.llm_diagnostics_history or [llm.diagnostics()]
        result.update(
            {
                "classification": None,
                "selected_links": [],
                "extracted_jobs": [],
                "verified_jobs": [],
                "llm_notes": engine.notes,
                "llm_diagnostics_history": diagnostics_history,
                "format_contract": {
                    "passed": False,
                    "strict_json": strict_json,
                    "failures": [f"{type(exc).__name__}: {exc}"],
                    **_diagnostic_flags(diagnostics_history),
                },
            }
        )
        return result

    diagnostics_history = engine.llm_diagnostics_history
    failures = _semantic_failures(
        expected=expected,
        classification_page_type=classification.page_type,
        recommended_action=classification.recommended_action,
        selected_urls=[item.url for item in selected_links],
        extracted_jobs=extracted_jobs,
        verified_jobs=verified_jobs,
    )
    flags = _diagnostic_flags(diagnostics_history)
    if strict_json and flags["json_repair_attempted"]:
        failures.append("LLM did not return strict JSON on the first attempt; JSON repair was required.")
    result.update(
        {
            "classification": classification.model_dump(),
            "selected_links": [item.model_dump() for item in selected_links],
            "extracted_jobs": [item.model_dump() for item in extracted_jobs],
            "verified_jobs": [
                {
                    "accepted": item.accepted,
                    "reasons": item.reasons,
                    "job": item.job.model_dump(),
                }
                for item in verified_jobs
            ],
            "llm_notes": engine.notes,
            "llm_diagnostics_history": diagnostics_history,
            "format_contract": {
                "passed": not failures,
                "strict_json": strict_json,
                "failures": failures,
                **flags,
            },
        }
    )
    return result


def _base_result(fixture: dict[str, object], page: FetchedPage, provider: str) -> dict[str, object]:
    return {
        "fixture": {
            "id": fixture.get("id"),
            "path": fixture.get("_path"),
            "company": fixture.get("company"),
            "description": fixture.get("description"),
        },
        "provider": provider,
        "page": {
            "final_url": page.final_url,
            "title": page.title,
            "status": page.status,
            "http_status": page.http_status,
            "text_chars": len(page.text),
            "link_count": len(page.links),
            "links_sample": [item.model_dump() for item in page.links[:10]],
        },
    }


def _diagnostic_flags(history: list[dict[str, object]]) -> dict[str, object]:
    return {
        "json_mode_fallback_used": any(bool(item.get("json_mode_fallback_used")) for item in history),
        "json_repair_attempted": any(bool(item.get("json_repair_attempted")) for item in history),
        "json_repair_succeeded": any(bool(item.get("json_repair_succeeded")) for item in history),
        "raw_previews": [item.get("raw_preview") for item in history if item.get("raw_preview")],
    }


def _semantic_failures(
    expected: dict[str, object],
    classification_page_type: str,
    recommended_action: str,
    selected_urls: list[str],
    extracted_jobs: list[JobOpening],
    verified_jobs,
) -> list[str]:
    failures: list[str] = []
    expected_page_type = expected.get("classification_page_type")
    if expected_page_type and classification_page_type != expected_page_type:
        failures.append(f"Expected page_type={expected_page_type!r}, got {classification_page_type!r}.")
    expected_action = expected.get("recommended_action")
    if expected_action and recommended_action != expected_action:
        failures.append(f"Expected recommended_action={expected_action!r}, got {recommended_action!r}.")
    for url in expected.get("must_select_urls", []):
        if url not in selected_urls:
            failures.append(f"Expected selected link missing: {url}")
    for fragment in expected.get("must_not_select_url_fragments", []):
        if any(fragment in url for url in selected_urls):
            failures.append(f"Noise link should not be selected: {fragment}")
    min_extracted_jobs = int(expected.get("min_extracted_jobs", 0) or 0)
    if len(extracted_jobs) < min_extracted_jobs:
        failures.append(f"Expected at least {min_extracted_jobs} extracted job(s), got {len(extracted_jobs)}.")
    accepted_jobs = [item.job for item in verified_jobs if item.accepted]
    min_verified_jobs = int(expected.get("min_verified_jobs", 0) or 0)
    if len(accepted_jobs) < min_verified_jobs:
        rejection_summary = [
            {"title": item.job.title, "reasons": item.reasons}
            for item in verified_jobs
            if not item.accepted
        ]
        failures.append(f"Expected at least {min_verified_jobs} verifier-accepted job(s), got {len(accepted_jobs)}. Rejections: {rejection_summary}")
    job_expectation = expected.get("job_must_match")
    if isinstance(job_expectation, dict):
        candidates = accepted_jobs or extracted_jobs
        if not candidates:
            failures.append("No job candidate available to check job_must_match.")
        elif not any(_job_matches(job, job_expectation) for job in candidates):
            failures.append(f"No extracted job matched expected fields: {job_expectation}")
    return failures


def _job_matches(job: JobOpening, expectation: dict[str, object]) -> bool:
    checks = [
        _contains_any(job.title, expectation.get("title_contains_any")),
        _equals_if_expected(job.category, expectation.get("category")),
        _equals_if_expected(job.status, expectation.get("status")),
        _contains_any(job.location, expectation.get("location_contains_any")),
        _contains_if_expected(job.deadline, expectation.get("deadline_contains")),
        _contains_any(job.skills_requirements, expectation.get("skills_include_any")),
        _contains_if_expected(job.apply_url, expectation.get("apply_url_contains")),
        _contains_any(job.evidence_text, expectation.get("evidence_contains_any")),
    ]
    return all(checks)


def _equals_if_expected(actual: str, expected: object) -> bool:
    if expected in (None, ""):
        return True
    return actual == str(expected)


def _contains_if_expected(actual: str, expected: object) -> bool:
    if expected in (None, ""):
        return True
    return str(expected).lower() in (actual or "").lower()


def _contains_any(actual: str, expected_items: object) -> bool:
    if not expected_items:
        return True
    if not isinstance(expected_items, list):
        expected_items = [expected_items]
    lower_actual = (actual or "").lower()
    return any(str(item).lower() in lower_actual for item in expected_items)
