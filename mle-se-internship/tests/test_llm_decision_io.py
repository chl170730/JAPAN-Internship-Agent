from __future__ import annotations

import asyncio
import json

import httpx

from app.core.decision import DecisionEngine, _json_payload
from app.core.config import Settings
from app.core.llm import LLMUnavailable, OpenAICompatibleLLM
from app.core.llm_probe import _compare_provider_results, _probe_provider
from app.core.models import ExtractedLink, FetchedPage, SearchResult


class CaptureLLM:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    async def json_chat(self, system: str, user: str):
        self.calls.append((system, user))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def test_json_payload_is_valid_json_not_python_repr() -> None:
    payload = _json_payload(
        {
            "company": "楽天",
            "links": [
                {
                    "url": "https://corp.rakuten.co.jp/careers/graduates/event/",
                    "text": "詳細はこちら",
                }
            ],
        }
    )

    decoded = json.loads(payload)
    assert decoded["company"] == "楽天"
    assert decoded["links"][0]["text"] == "詳細はこちら"
    assert "'company'" not in payload


def test_openai_compatible_llm_can_be_configured_for_api_probe() -> None:
    llm = OpenAICompatibleLLM(
        base_url="https://api.example.com/v1",
        model="strong-api-model",
        api_key="secret",
        timeout_seconds=45,
    )

    assert llm.status() == {
        "base_url": "https://api.example.com/v1",
        "model": "strong-api-model",
        "has_api_key": True,
        "timeout_seconds": 45,
    }
    assert llm._headers() == {"Authorization": "Bearer secret"}


def test_llm_timeout_error_includes_exception_type_and_timeout() -> None:
    asyncio.run(_run_llm_timeout_error_includes_exception_type_and_timeout())


async def _run_llm_timeout_error_includes_exception_type_and_timeout() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=request)

    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def mock_client(*args, **kwargs):
        return original_client(*args, transport=transport, **kwargs)

    httpx.AsyncClient = mock_client
    try:
        llm = OpenAICompatibleLLM(base_url="https://api.example.com/v1", model="model", timeout_seconds=12)
        try:
            await llm.json_chat("system", "user")
        except LLMUnavailable as exc:
            message = str(exc)
        else:
            raise AssertionError("expected LLMUnavailable")
    finally:
        httpx.AsyncClient = original_client

    assert "ReadTimeout" in message
    assert "12s" in message


def test_schema_error_does_not_disable_later_llm_decisions() -> None:
    asyncio.run(_run_schema_error_does_not_disable_later_llm_decisions())


async def _run_schema_error_does_not_disable_later_llm_decisions() -> None:
    llm = CaptureLLM(
        [
            {
                "candidates": [
                    {
                        "url": "https://example.co.jp/recruit/",
                        "title": "採用情報",
                        "source_type": "official|unknown",
                    }
                ]
            },
            {
                "page_type": "official_recruiting_home",
                "has_target_info": False,
                "should_continue": True,
                "confidence": 0.91,
                "evidence_text": "採用情報",
                "recommended_action": "select_next_links",
            },
        ]
    )
    engine = DecisionEngine(llm=llm)

    ranked = await engine.rank_search_results(
        "Example",
        [SearchResult(title="採用情報", url="https://example.co.jp/recruit/", snippet="インターンシップ エンジニア")],
    )
    assert ranked
    assert engine.llm_disabled is False

    classification = await engine.classify_page(
        "Example",
        FetchedPage(
            url="https://example.co.jp/recruit/",
            final_url="https://example.co.jp/recruit/",
            title="採用情報",
            text="採用情報 新卒 インターンシップ",
        ),
    )

    assert classification.page_type == "official_recruiting_home"
    assert len(llm.calls) == 2
    assert json.loads(llm.calls[0][1])["task"] == "rank_search_results"
    assert json.loads(llm.calls[1][1])["task"] == "classify_crawled_page"


def test_transport_failure_disables_later_llm_calls_in_same_run() -> None:
    asyncio.run(_run_transport_failure_disables_later_llm_calls_in_same_run())


async def _run_transport_failure_disables_later_llm_calls_in_same_run() -> None:
    llm = CaptureLLM([LLMUnavailable("model endpoint down")])
    engine = DecisionEngine(llm=llm)

    queries = await engine.generate_queries("Example")
    assert queries.queries
    assert engine.llm_disabled is True

    classification = await engine.classify_page(
        "Example",
        FetchedPage(
            url="https://example.co.jp/recruit/",
            final_url="https://example.co.jp/recruit/",
            title="採用情報",
            text="採用情報 新卒",
        ),
    )

    assert classification.page_type == "official_recruiting_home"
    assert len(llm.calls) == 1
    assert any("LLM disabled after a previous failed call" in note for note in engine.notes)


def test_api_probe_reports_missing_configuration_without_network_call() -> None:
    asyncio.run(_run_api_probe_reports_missing_configuration_without_network_call())


async def _run_api_probe_reports_missing_configuration_without_network_call() -> None:
    result = await _probe_provider(
        "Rakuten",
        FetchedPage(
            url="https://corp.example.co.jp/careers/graduates/recruit_engineer/",
            final_url="https://corp.example.co.jp/careers/graduates/recruit_engineer/",
            title="エンジニア職",
            text="2028年入社向け 夏のインターンシップ",
            links=[ExtractedLink(url="https://corp.example.co.jp/careers/graduates/event/", text="詳細はこちら")],
        ),
        "api",
        Settings(api_llm_base_url="", api_llm_model="", api_llm_api_key=""),
    )

    assert result["configured"] is False
    assert "API_LLM_BASE_URL" in result["error"]


def test_probe_comparison_flags_api_stronger_link_selection() -> None:
    comparison = _compare_provider_results(
        {
            "local": {"selected_links": [], "extracted_jobs": []},
            "api": {
                "configured": True,
                "selected_links": [{"url": "https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/"}],
                "extracted_jobs": [],
            },
        }
    )

    assert comparison["status"] == "api_stronger_on_link_selection"
