from app.core.llm_health import _classify_unavailable, _ollama_root_from_openai_base


def test_ollama_root_from_openai_base_removes_v1_suffix() -> None:
    assert _ollama_root_from_openai_base("http://127.0.0.1:11434/v1") == "http://127.0.0.1:11434"
    assert _ollama_root_from_openai_base("http://127.0.0.1:11434/custom/v1") == "http://127.0.0.1:11434/custom"


def test_classify_unavailable_distinguishes_connection_from_timeout() -> None:
    assert "not reachable" in _classify_unavailable("ConnectError: All connection attempts failed")
    assert "did not answer before timeout" in _classify_unavailable("ReadTimeout: request timed out after 300s")
