from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.config import Settings, get_settings


class LLMUnavailable(RuntimeError):
    pass


class LocalLLM:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def json_chat(self, system: str, user: str) -> dict[str, Any]:
        url = self.settings.local_llm_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.local_llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
        }
        try:
            async with httpx.AsyncClient(timeout=self.settings.llm_timeout_seconds) as client:
                response = await client.post(url, json=payload)
                response.raise_for_status()
        except Exception as exc:
            raise LLMUnavailable(str(exc)) from exc
        data = response.json()
        content = data["choices"][0]["message"]["content"]
        return parse_json(content)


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
        "base_url": settings.local_llm_base_url,
        "model": settings.local_llm_model,
        "required": settings.llm_required,
    }
