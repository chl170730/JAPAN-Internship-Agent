from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.config import Settings, get_settings


class LLMUnavailable(RuntimeError):
    pass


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

    async def json_chat(self, system: str, user: str) -> dict[str, Any]:
        if not self.base_url:
            raise LLMUnavailable("LLM base URL is not configured")
        if not self.model:
            raise LLMUnavailable("LLM model is not configured")
        url = self.base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        headers = self._headers()
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: request timed out after {self.timeout_seconds}s") from exc
        except httpx.HTTPStatusError as exc:
            text = exc.response.text[:500] if exc.response is not None else ""
            raise LLMUnavailable(f"{type(exc).__name__}: HTTP {exc.response.status_code} from {url}: {text}") from exc
        except httpx.RequestError as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: request to {url} failed: {exc}") from exc
        except Exception as exc:
            raise LLMUnavailable(f"{type(exc).__name__}: {exc}") from exc
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        return parse_json(content)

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
        }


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


def parse_json(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    decoder = json.JSONDecoder()
    try:
        value, _ = decoder.raw_decode(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, flags=re.S)
        if not match:
            raise
        value, _ = decoder.raw_decode(match.group(0))
    if not isinstance(value, dict):
        raise ValueError("LLM response must be a JSON object")
    return value


def llm_status(settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    return {
        "local": LocalLLM(settings).status(),
        "api": api_llm(settings).status(),
        "required": settings.llm_required,
    }
