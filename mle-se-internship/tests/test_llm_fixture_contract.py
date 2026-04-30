from __future__ import annotations

import asyncio
import json
import os

import pytest

from app.core.decision import DecisionEngine
from app.core.fixture_probe import load_page_fixture, probe_fixture
from app.core.models import FetchedPage
from app.core.verifier import EvidenceVerifier


def test_rakuten_fixture_matches_real_crawler_shape_and_fallback_expectations() -> None:
    fixture = load_page_fixture("rakuten")
    page = FetchedPage.model_validate(fixture["page"])

    assert page.status == "ok"
    assert page.http_status == 200
    assert page.final_url == "https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/"
    assert "2028年入社向け 夏のインターンシップ" in page.text
    assert len(page.links) >= 2

    engine = DecisionEngine()
    classification = engine._classify_page_fallback(page)
    selected = engine._select_links_fallback(page.links)
    selected_urls = {item.url for item in selected}

    assert classification.page_type == "internship_program"
    assert classification.recommended_action == "select_next_links"
    assert "https://corp.rakuten.co.jp/careers/graduates/event/natsunojin-2028joiners/" in selected_urls
    assert "https://corp.rakuten.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/" in selected_urls
    assert all("/news/" not in url and "/topics/" not in url for url in selected_urls)


def test_rakuten_detail_fixture_extracts_verifier_accepted_job_with_fallback() -> None:
    fixture = load_page_fixture("rakuten-tech-camp-detail")
    page = FetchedPage.model_validate(fixture["page"])
    engine = DecisionEngine()

    classification = engine._classify_page_fallback(page)
    jobs = engine._extract_jobs_fallback("Rakuten", page)
    verified = [EvidenceVerifier().verify(job, page, page.final_url) for job in jobs]

    assert classification.page_type == "job_detail"
    assert classification.recommended_action == "extract_jobs"
    assert jobs
    assert any(item.accepted for item in verified)
    assert any("Python" in job.skills_requirements for job in jobs)


@pytest.mark.skipif(os.getenv("RUN_LLM_CONTRACT_TESTS") != "1", reason="Set RUN_LLM_CONTRACT_TESTS=1 to call the configured real LLM.")
def test_configured_llm_returns_strict_json_for_rakuten_crawler_fixture() -> None:
    provider = os.getenv("LLM_CONTRACT_PROVIDER", "local")
    result = asyncio.run(probe_fixture("rakuten", provider=provider, strict_json=True))

    assert result["format_contract"]["passed"], json.dumps(result, ensure_ascii=False, indent=2)


@pytest.mark.skipif(os.getenv("RUN_LLM_CONTRACT_TESTS") != "1", reason="Set RUN_LLM_CONTRACT_TESTS=1 to call the configured real LLM.")
def test_configured_llm_extracts_rakuten_detail_fixture() -> None:
    provider = os.getenv("LLM_CONTRACT_PROVIDER", "local")
    result = asyncio.run(probe_fixture("rakuten-tech-camp-detail", provider=provider, strict_json=True))

    assert result["format_contract"]["passed"], json.dumps(result, ensure_ascii=False, indent=2)
