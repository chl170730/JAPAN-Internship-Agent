from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

import httpx

from app.core.config import Settings, get_settings
from app.core.llm import LLMInvalidJSON, LLMUnavailable, LocalLLM, api_llm


async def check_llm_health(provider: str = "local", settings: Settings | None = None) -> dict[str, object]:
    settings = settings or get_settings()
    provider = (provider or "local").strip().lower()
    llm = api_llm(settings) if provider == "api" else LocalLLM(settings)
    result: dict[str, object] = {
        "provider": provider,
        "llm": llm.status(),
        "endpoint_reachable": False,
        "chat_json_ok": False,
        "likely_cause": "",
        "error": "",
        "diagnostics": {},
    }
    if provider == "local":
        result["ollama_tags"] = await _check_ollama_tags(settings)
        result["endpoint_reachable"] = bool(result["ollama_tags"].get("reachable"))
        if not result["endpoint_reachable"]:
            result["likely_cause"] = "Ollama is not listening on the configured local port, or the port is blocked."
            result["error"] = str(result["ollama_tags"].get("error") or "")
            return result

    try:
        payload = await llm.json_chat(
            "Return strict JSON only. Schema: {\"ok\": true}",
            "Return exactly {\"ok\": true}.",
        )
        result["chat_json_ok"] = payload.get("ok") is True
        result["endpoint_reachable"] = True
        result["diagnostics"] = llm.diagnostics()
        if result["chat_json_ok"]:
            result["likely_cause"] = "LLM endpoint is reachable and can return JSON for a minimal prompt."
        else:
            result["likely_cause"] = "LLM endpoint responded, but the minimal JSON payload did not match the expected schema."
    except LLMInvalidJSON as exc:
        result["endpoint_reachable"] = True
        result["diagnostics"] = llm.diagnostics()
        result["likely_cause"] = "Model responded but did not return valid JSON."
        result["error"] = str(exc)
    except LLMUnavailable as exc:
        result["diagnostics"] = llm.diagnostics()
        result["likely_cause"] = _classify_unavailable(str(exc))
        result["error"] = str(exc)
    return result


async def _check_ollama_tags(settings: Settings) -> dict[str, object]:
    root = _ollama_root_from_openai_base(settings.local_llm_base_url)
    url = root.rstrip("/") + "/api/tags"
    try:
        async with httpx.AsyncClient(timeout=min(settings.llm_timeout_seconds, 10)) as client:
            response = await client.get(url)
            response.raise_for_status()
        data = response.json()
        models = [item.get("name") for item in data.get("models", []) if item.get("name")]
        return {
            "url": url,
            "reachable": True,
            "configured_model_present": settings.local_llm_model in models,
            "models": models,
        }
    except Exception as exc:
        return {"url": url, "reachable": False, "error": f"{type(exc).__name__}: {exc}"}


def _ollama_root_from_openai_base(base_url: str) -> str:
    parts = urlsplit(base_url or "http://127.0.0.1:11434/v1")
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3] or ""
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def _classify_unavailable(message: str) -> str:
    lower = message.lower()
    if "all connection attempts failed" in lower or "could not connect" in lower or "connection refused" in lower:
        return "LLM service is not reachable; start Ollama or fix LOCAL_LLM_OPENAI_BASE_URL."
    if "timed out" in lower or "readtimeout" in lower:
        return "LLM endpoint accepted the request but did not answer before timeout; check model loading, CPU/RAM pressure, or use a smaller/faster model."
    if "404" in lower and "model" in lower:
        return "The configured model is likely not installed or not served by the provider."
    return "LLM transport failed before a valid JSON decision could be returned."
