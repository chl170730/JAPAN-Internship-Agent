from __future__ import annotations

import asyncio
import json

import httpx

from app.core.decision import DecisionEngine, _coerce_page_classification, _decision_llm, _json_payload
from app.core.config import Settings
from app.core.llm import LLMInvalidJSON, LLMUnavailable, OpenAICompatibleLLM, parse_json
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

    status = llm.status()
    assert status["base_url"] == "https://api.example.com/v1"
    assert status["model"] == "strong-api-model"
    assert status["has_api_key"] is True
    assert status["timeout_seconds"] == 45
    assert status["json_mode"] == "auto"
    assert status["repair_json"] is True
    assert status["raw_preview_chars"] == 500
    assert llm._headers() == {"Authorization": "Bearer secret"}


def test_parse_json_accepts_markdown_wrapped_object() -> None:
    assert parse_json('```json\n{"ok": true}\n```') == {"ok": True}


def test_parse_json_invalid_error_includes_raw_preview() -> None:
    try:
        parse_json("not json at all", raw_preview_chars=8, finish_reason="stop")
    except LLMInvalidJSON as exc:
        message = str(exc)
    else:
        raise AssertionError("expected LLMInvalidJSON")

    assert "content_length=15" in message
    assert "raw_preview='not json'" in message
    assert "finish_reason='stop'" in message


def test_parse_json_broken_embedded_object_uses_invalid_json_error() -> None:
    try:
        parse_json('prefix {"ok": } suffix', raw_preview_chars=30)
    except LLMInvalidJSON as exc:
        message = str(exc)
    else:
        raise AssertionError("expected LLMInvalidJSON")

    assert "content_length=" in message
    assert "raw_preview='prefix" in message


def test_decision_llm_provider_selects_api_model() -> None:
    settings = Settings(
        decision_llm_provider="api",
        api_llm_base_url="https://api.example.com/v1",
        api_llm_model="strong-api-model",
        api_llm_api_key="secret",
    )
    llm = _decision_llm(settings)

    assert llm.status()["base_url"] == "https://api.example.com/v1"
    assert llm.status()["model"] == "strong-api-model"


def test_decision_llm_provider_defaults_to_local_model() -> None:
    settings = Settings(
        decision_llm_provider="local",
        local_llm_base_url="http://127.0.0.1:11434/v1",
        local_llm_model="qwen2.5:7b-instruct",
    )
    llm = _decision_llm(settings)

    assert llm.status()["base_url"] == "http://127.0.0.1:11434/v1"
    assert llm.status()["model"] == "qwen2.5:7b-instruct"


def test_page_classification_coerces_common_llm_page_type_aliases() -> None:
    classification = _coerce_page_classification(
        {
            "page_type": "job_posting",
            "has_target_info": True,
            "should_continue": False,
            "confidence": 0.82,
            "evidence_text": "Internship opening",
            "recommended_action": "extract_jobs",
        }
    )

    assert classification.page_type == "job_detail"
    assert classification.recommended_action == "extract_jobs"


def test_link_selection_merges_llm_with_deterministic_high_signal_links() -> None:
    asyncio.run(_run_link_selection_merges_llm_with_deterministic_high_signal_links())


async def _run_link_selection_merges_llm_with_deterministic_high_signal_links() -> None:
    llm = CaptureLLM(
        [
            {
                "selected_links": [
                    {
                        "url": "https://corp.rakuten.co.jp/careers/engineer/",
                        "score": 0.9,
                        "reason": "LLM selected a broad engineer page.",
                    }
                ]
            }
        ]
    )
    engine = DecisionEngine(llm=llm)
    page = FetchedPage(
        url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
        final_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
        title="エンジニア職 | 新卒採用",
        text="2028年入社向け 夏のインターンシップ Rakuten TECH Camp 長期インターンシップ",
    )
    links = [
        ExtractedLink(
            url="https://corp.rakuten.co.jp/careers/engineer/",
            text="職種紹介 | エンジニア",
        ),
        ExtractedLink(
            url="https://corp.rakuten.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
            text="Rakuten TECH Camp 詳細はこちら 長期インターンシップ Software Engineer 2028年入社向け",
        ),
    ]

    selected = await engine.select_links("Rakuten", page, links)

    assert selected[0].url == "https://corp.rakuten.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/"
    assert selected[0].score == 0.95
    assert any(item.url == "https://corp.rakuten.co.jp/careers/engineer/" for item in selected)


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


def test_json_mode_response_format_is_sent_and_valid_json_succeeds() -> None:
    asyncio.run(_run_json_mode_response_format_is_sent_and_valid_json_succeeds())


async def _run_json_mode_response_format_is_sent_and_valid_json_succeeds() -> None:
    seen_payloads = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(json.loads(request.content.decode()))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]},
        )

    llm = OpenAICompatibleLLM(
        Settings(llm_json_mode="auto"),
        base_url="https://api.example.com/v1",
        model="model",
        timeout_seconds=12,
    )
    result = await _with_mock_httpx(handler, llm.json_chat("system", "user"))

    assert result == {"ok": True}
    assert seen_payloads[0]["response_format"] == {"type": "json_object"}
    assert "Output must be one JSON object" in seen_payloads[0]["messages"][0]["content"]


def test_json_mode_unsupported_retries_without_response_format() -> None:
    asyncio.run(_run_json_mode_unsupported_retries_without_response_format())


async def _run_json_mode_unsupported_retries_without_response_format() -> None:
    seen_payloads = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        seen_payloads.append(payload)
        if "response_format" in payload:
            return httpx.Response(400, json={"error": "unsupported response_format"}, request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok": true}'}, "finish_reason": "stop"}]})

    llm = OpenAICompatibleLLM(
        Settings(llm_json_mode="auto"),
        base_url="https://api.example.com/v1",
        model="model",
        timeout_seconds=12,
    )
    result = await _with_mock_httpx(handler, llm.json_chat("system", "user"))

    assert result == {"ok": True}
    assert "response_format" in seen_payloads[0]
    assert "response_format" not in seen_payloads[1]
    assert llm.diagnostics()["json_mode_fallback_used"] is True


def test_non_json_response_is_repaired_once() -> None:
    asyncio.run(_run_non_json_response_is_repaired_once())


async def _run_non_json_response_is_repaired_once() -> None:
    seen_payloads = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        seen_payloads.append(payload)
        content = "Here is the answer: ok" if len(seen_payloads) == 1 else '{"ok": true}'
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    llm = OpenAICompatibleLLM(
        Settings(llm_json_mode="off", llm_repair_json=True, llm_raw_preview_chars=20),
        base_url="https://api.example.com/v1",
        model="model",
        timeout_seconds=12,
    )
    result = await _with_mock_httpx(handler, llm.json_chat("system", "user"))

    assert result == {"ok": True}
    assert len(seen_payloads) == 2
    assert seen_payloads[1]["messages"][-1]["content"].startswith("Convert the previous response")
    assert llm.diagnostics()["json_repair_attempted"] is True
    assert llm.diagnostics()["json_repair_succeeded"] is True


def test_non_json_response_and_repair_failure_preserves_raw_preview() -> None:
    asyncio.run(_run_non_json_response_and_repair_failure_preserves_raw_preview())


async def _run_non_json_response_and_repair_failure_preserves_raw_preview() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "still not json"}, "finish_reason": "stop"}]})

    llm = OpenAICompatibleLLM(
        Settings(llm_json_mode="off", llm_repair_json=True, llm_raw_preview_chars=7),
        base_url="https://api.example.com/v1",
        model="model",
        timeout_seconds=12,
    )
    try:
        await _with_mock_httpx(handler, llm.json_chat("system", "user"))
    except LLMInvalidJSON as exc:
        message = str(exc)
    else:
        raise AssertionError("expected LLMInvalidJSON")

    assert "raw_preview='still n'" in message
    assert llm.diagnostics()["json_repair_attempted"] is True
    assert llm.diagnostics()["json_repair_succeeded"] is False


def test_decision_classification_uses_repaired_json() -> None:
    asyncio.run(_run_decision_classification_uses_repaired_json())


async def _run_decision_classification_uses_repaired_json() -> None:
    seen_payloads = []

    async def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode())
        seen_payloads.append(payload)
        content = (
            "I found a recruiting page."
            if len(seen_payloads) == 1
            else json.dumps(
                {
                    "page_type": "official_recruiting_home",
                    "has_target_info": False,
                    "should_continue": True,
                    "confidence": 0.91,
                    "evidence_text": "採用情報",
                    "recommended_action": "select_next_links",
                }
            )
        )
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]})

    settings = Settings(llm_json_mode="off", llm_repair_json=True, llm_raw_preview_chars=80)
    llm = OpenAICompatibleLLM(settings, base_url="https://api.example.com/v1", model="model", timeout_seconds=12)
    engine = DecisionEngine(settings=settings, llm=llm)
    page = FetchedPage(
        url="https://example.co.jp/recruit/",
        final_url="https://example.co.jp/recruit/",
        title="採用情報",
        text="採用情報 新卒 インターンシップ",
    )

    classification = await _with_mock_httpx(handler, engine.classify_page("Example", page))

    assert classification.page_type == "official_recruiting_home"
    assert llm.diagnostics()["json_repair_attempted"] is True
    assert llm.diagnostics()["json_repair_succeeded"] is True
    assert any("LLM JSON repair attempted and succeeded" in note for note in engine.notes)
    assert engine.llm_disabled is False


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


def test_llm_timeout_does_not_disable_later_llm_calls_in_same_run() -> None:
    asyncio.run(_run_llm_timeout_does_not_disable_later_llm_calls_in_same_run())


async def _run_llm_timeout_does_not_disable_later_llm_calls_in_same_run() -> None:
    llm = CaptureLLM(
        [
            LLMUnavailable("ReadTimeout: request timed out after 60.0s"),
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

    queries = await engine.generate_queries("Example")
    assert queries.queries
    assert engine.llm_disabled is False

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
    assert len(llm.calls) == 2
    assert not any("LLM disabled after a previous failed call" in note for note in engine.notes)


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


async def _with_mock_httpx(handler, awaitable):
    transport = httpx.MockTransport(handler)
    original_client = httpx.AsyncClient

    def mock_client(*args, **kwargs):
        return original_client(*args, transport=transport, **kwargs)

    httpx.AsyncClient = mock_client
    try:
        return await awaitable
    finally:
        httpx.AsyncClient = original_client
