from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.config import Settings, get_settings


class LLMUnavailable(RuntimeError):
    pass


class LLMInvalidJSON(ValueError):
    def __init__(self, content: str, raw_preview_chars: int = 500, finish_reason: str = "", detail: str = "invalid JSON") -> None:
        self.content_length = len(content or "")
        self.raw_preview = (content or "")[:raw_preview_chars]
        self.finish_reason = finish_reason or ""
        self.detail = detail
        finish = f" finish_reason={self.finish_reason!r}" if self.finish_reason else ""
        super().__init__(f"LLM returned non-JSON content_length={self.content_length}{finish} raw_preview={self.raw_preview!r}")


class OpenAICompatibleLLM:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        base_url: str = "",
        model: str = "",
        api_key: str = "",
        timeout_seconds: float | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.base_url = base_url or self.settings.local_llm_base_url
        self.model = model or self.settings.local_llm_model
        self.api_key = api_key or self.settings.local_llm_api_key
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else self.settings.llm_timeout_seconds
        self.last_call: dict[str, object] = {}

    async def json_chat(self, system: str, user: str) -> dict[str, Any]:
        if not self.base_url:
            raise LLMUnavailable("LLM base URL is not configured")
        if not self.model:
            raise LLMUnavailable("LLM model is not configured")
        url = self.base_url.rstrip("/") + "/chat/completions"
        headers = self._headers()
        self.last_call = {
            "json_mode": self.settings.llm_json_mode,
            "json_mode_fallback_used": False,
            "json_repair_attempted": False,
            "json_repair_succeeded": False,
            "raw_preview": "",
            "finish_reason": "",
        }
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await self._post_chat(client, url, headers, _messages(system, user), use_response_format=_should_use_response_format(self.settings.llm_json_mode))
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: request timed out after {self.timeout_seconds}s") from exc
        except httpx.HTTPStatusError as exc:
            if _should_retry_without_response_format(exc, self.settings.llm_json_mode):
                self.last_call["json_mode_fallback_used"] = True
                try:
                    async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                        response = await self._post_chat(client, url, headers, _messages(system, user), use_response_format=False)
                except Exception as retry_exc:
                    raise _transport_error(retry_exc, url, self.timeout_seconds) from retry_exc
            else:
                text = exc.response.text[:500] if exc.response is not None else ""
                raise LLMUnavailable(f"{type(exc).__name__}: HTTP {exc.response.status_code} from {url}: {text}") from exc
        except httpx.RequestError as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: request to {url} failed: {exc}") from exc
        except Exception as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
        content, finish_reason = _content_and_finish_reason(response)
        try:
            return parse_json(content, self.settings.llm_raw_preview_chars, finish_reason)
        except LLMInvalidJSON as exc:
            self._record_invalid_json(exc)
            if not self.settings.llm_repair_json:
                raise
            self.last_call["json_repair_attempted"] = True
            repair_messages = _repair_messages(system, user, content)
            repair_use_response_format = _should_use_response_format(self.settings.llm_json_mode) and not bool(self.last_call.get("json_mode_fallback_used"))
            try:
                async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                    repair_response = await self._post_chat(
                        client,
                        url,
                        headers,
                        repair_messages,
                        use_response_format=repair_use_response_format,
                    )
            except httpx.HTTPStatusError as repair_exc:
                if _should_retry_without_response_format(repair_exc, self.settings.llm_json_mode):
                    self.last_call["json_mode_fallback_used"] = True
                    try:
                        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                            repair_response = await self._post_chat(client, url, headers, repair_messages, use_response_format=False)
                    except Exception as retry_exc:
                        raise _transport_error(retry_exc, url, self.timeout_seconds) from retry_exc
                else:
                    raise _transport_error(repair_exc, url, self.timeout_seconds) from repair_exc
            except Exception as repair_exc:
                raise _transport_error(repair_exc, url, self.timeout_seconds) from repair_exc
            repair_content, repair_finish_reason = _content_and_finish_reason(repair_response)
            try:
                repaired = parse_json(repair_content, self.settings.llm_raw_preview_chars, repair_finish_reason)
                self.last_call["json_repair_succeeded"] = True
                return repaired
            except LLMInvalidJSON as repair_invalid:
                self._record_invalid_json(repair_invalid)
                raise repair_invalid

    async def _post_chat(
        self,
        client: httpx.AsyncClient,
        url: str,
        headers: dict[str, str],
        messages: list[dict[str, str]],
        use_response_format: bool,
    ) -> httpx.Response:
        payload: dict[str, object] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
        }
        if use_response_format:
            payload["response_format"] = {"type": "json_object"}
        response = await client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return response

    def _record_invalid_json(self, exc: LLMInvalidJSON) -> None:
        self.last_call["raw_preview"] = exc.raw_preview
        self.last_call["content_length"] = exc.content_length
        self.last_call["finish_reason"] = exc.finish_reason

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            return {}
        return {"Authorization": f"Bearer {self.api_key}"}

    def status(self) -> dict[str, object]:
        return {
            "base_url": self.base_url,
            "model": self.model,
            "has_api_key": bool(self.api_key),
            "timeout_seconds": self.timeout_seconds,
            "json_mode": self.settings.llm_json_mode,
            "repair_json": self.settings.llm_repair_json,
            "raw_preview_chars": self.settings.llm_raw_preview_chars,
        }

    def diagnostics(self) -> dict[str, object]:
        return dict(self.last_call)


class LocalLLM(OpenAICompatibleLLM):
    def __init__(self, settings: Settings | None = None) -> None:
        settings = settings or get_settings()
        super().__init__(
            settings,
            base_url=settings.local_llm_base_url,
            model=settings.local_llm_model,
            api_key=settings.local_llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
        )


def api_llm(settings: Settings | None = None) -> OpenAICompatibleLLM:
    settings = settings or get_settings()
    return OpenAICompatibleLLM(
        settings,
        base_url=settings.api_llm_base_url,
        model=settings.api_llm_model,
        api_key=settings.api_llm_api_key,
        timeout_seconds=settings.api_llm_timeout_seconds,
    )


def parse_json(content: str, raw_preview_chars: int = 500, finish_reason: str = "") -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(text)
    except json.JSONDecodeError as exc:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise LLMInvalidJSON(content, raw_preview_chars, finish_reason, detail=str(exc)) from None
        try:
            value, _ = decoder.raw_decode(match.group(0))
        except json.JSONDecodeError as inner_exc:
            raise LLMInvalidJSON(content, raw_preview_chars, finish_reason, detail=str(inner_exc)) from None
    if not isinstance(value, dict):
        raise LLMInvalidJSON(content, raw_preview_chars, finish_reason, detail="JSON root must be an object")
    return value


def llm_status(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    return {
        "local": LocalLLM(settings).status(),
        "api": api_llm(settings).status(),
        "required": settings.llm_required,
    }


def _messages(system: str, user: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _json_contract(system)},
        {"role": "user", "content": user},
    ]


def _json_contract(system: str) -> str:
    contract = "Output must be one JSON object starting with `{` and ending with `}`. Do not output markdown, prose, code fences, or an empty response."
    return f"{system.rstrip()}\n{contract}"


def _repair_messages(system: str, user: str, previous: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": _json_contract(system)},
        {"role": "user", "content": user},
        {"role": "assistant", "content": previous or ""},
        {
            "role": "user",
            "content": "Convert the previous response into strict JSON matching the requested schema. Output exactly one JSON object.",
        },
    ]


def _should_use_response_format(json_mode: str) -> bool:
    return (json_mode or "auto").lower() in {"auto", "response_format", "json_object", "strict"}


def _should_retry_without_response_format(exc: httpx.HTTPStatusError, json_mode: str) -> bool:
    if (json_mode or "auto").lower() != "auto":
        return False
    return exc.response is not None and exc.response.status_code in {400, 422}


def _content_and_finish_reason(response: httpx.Response) -> tuple[str, str]:
    data = response.json()
    choice = data["choices"][0]
    return str(choice.get("message", {}).get("content") or ""), str(choice.get("finish_reason") or "")


def _transport_error(exc: Exception, url: str, timeout_seconds: float) -> LLMUnavailable:
    if isinstance(exc, LLMUnavailable):
        return exc
    if isinstance(exc, httpx.TimeoutException):
        return LLMUnavailable(f"{type(exc).__name__}: request timed out after {timeout_seconds}s")
    if isinstance(exc, httpx.HTTPStatusError):
        text = exc.response.text[:500] if exc.response is not None else ""
        status = exc.response.status_code if exc.response is not None else "unknown"
        return LLMUnavailable(f"{type(exc).__name__}: HTTP {status} from {url}: {text}")
    if isinstance(exc, httpx.RequestError):
        return LLMUnavailable(f"{type(exc).__name__}: request to {url} failed: {exc}")
    return LLMUnavailable(f"{type(exc).__name__}: {exc}")
