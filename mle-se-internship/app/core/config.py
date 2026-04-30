from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_env_file() -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_env_file()


ALLOWED_EXTERNAL_ATS_DOMAINS = [
    "greenhouse.io",
    "boards.greenhouse.io",
    "lever.co",
    "jobs.lever.co",
    "smartrecruiters.com",
    "jobs.smartrecruiters.com",
    "workable.com",
    "apply.workable.com",
    "myworkdayjobs.com",
    "workdayjobs.com",
    "hrmos.co",
    "herp.careers",
    "talentio.com",
    "green-japan.com",
    "wantedly.com",
    "mynavi.jp",
    "job.mynavi.jp",
    "rikunabi.com",
    "job.rikunabi.com",
    "job.axol.jp",
    "i-web.jpn.com",
    "amazon.jobs",
    "jobs.apple.com",
    "careers.google.com",
    "jobs.careers.microsoft.com",
]


OFFICIAL_HINTS = [
    "career",
    "careers",
    "recruit",
    "recruiting",
    "jobs",
    "採用",
    "新卒",
    "インターン",
    "intern",
]


@dataclass(frozen=True)
class Settings:
    db_path: str = os.getenv("INTERNSHIP_DB_PATH", "data/internships.db")
    search_provider: str = os.getenv("SEARCH_PROVIDER", "ddg_html")
    brave_api_key: str = os.getenv("BRAVE_SEARCH_API_KEY", "")
    bing_api_key: str = os.getenv("BING_SEARCH_API_KEY", "")
    serpapi_api_key: str = os.getenv("SERPAPI_API_KEY", "")
    tavily_api_key: str = os.getenv("TAVILY_API_KEY", "")
    local_llm_base_url: str = os.getenv("LOCAL_LLM_OPENAI_BASE_URL", os.getenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:11434/v1"))
    local_llm_model: str = os.getenv("LOCAL_LLM_MODEL", "qwen2.5:7b-instruct")
    local_llm_api_key: str = os.getenv("LOCAL_LLM_API_KEY", "")
    llm_timeout_seconds: float = float(os.getenv("LOCAL_LLM_TIMEOUT", "12"))
    api_llm_base_url: str = os.getenv("API_LLM_BASE_URL", "")
    api_llm_model: str = os.getenv("API_LLM_MODEL", "")
    api_llm_api_key: str = os.getenv("API_LLM_API_KEY", os.getenv("OPENAI_API_KEY", ""))
    api_llm_timeout_seconds: float = float(os.getenv("API_LLM_TIMEOUT", os.getenv("LOCAL_LLM_TIMEOUT", "30")))
    decision_llm_provider: str = os.getenv("DECISION_LLM_PROVIDER", "local")
    llm_json_mode: str = os.getenv("LLM_JSON_MODE", "auto")
    llm_raw_preview_chars: int = int(os.getenv("LLM_RAW_PREVIEW_CHARS", "500"))
    llm_repair_json: bool = os.getenv("LLM_REPAIR_JSON", "1") == "1"
    llm_required: bool = os.getenv("LLM_REQUIRED", "0") == "1"
    fetch_timeout_seconds: float = float(os.getenv("FETCH_TIMEOUT", "18"))
    max_depth: int = int(os.getenv("MAX_DEPTH", "2"))
    max_pages_per_company: int = int(os.getenv("MAX_PAGES_PER_COMPANY", "30"))
    max_links_per_page: int = int(os.getenv("MAX_LINKS_PER_PAGE", "15"))
    min_link_score: float = float(os.getenv("MIN_LINK_SCORE", "0.35"))
    max_seconds_per_company: float = float(os.getenv("MAX_SECONDS_PER_COMPANY", "180"))
    max_retry_attempts: int = int(os.getenv("MAX_RETRY_ATTEMPTS", "3"))
    max_render_seconds: float = float(os.getenv("MAX_RENDER_SECONDS", "20"))
    max_interactions_per_page: int = int(os.getenv("MAX_INTERACTIONS_PER_PAGE", "8"))
    digest_top_blocks: int = int(os.getenv("DIGEST_TOP_BLOCKS", "8"))
    digest_top_links: int = int(os.getenv("DIGEST_TOP_LINKS", "20"))
    browser_fallback: str = os.getenv("BROWSER_FALLBACK", "auto")
    allowed_external_domains: list[str] = field(default_factory=lambda: ALLOWED_EXTERNAL_ATS_DOMAINS.copy())


def get_settings() -> Settings:
    return Settings()
