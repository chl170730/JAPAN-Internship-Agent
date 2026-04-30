from __future__ import annotations

from html import escape

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.db import Database
from app.core.models import JobOpening, SearchOutcome
from app.web.app import create_app


def test_web_model_provider_can_switch_to_configured_api(tmp_path) -> None:
    client = TestClient(
        create_app(
            str(tmp_path / "test.db"),
            Settings(
                decision_llm_provider="local",
                api_llm_base_url="https://api.example.com/v1",
                api_llm_model="strong-api-model",
                api_llm_api_key="secret",
            ),
        )
    )

    before = client.get("/api/status").json()
    assert before["llm"]["provider"] == "local"
    assert before["llm"]["api"]["configured"] is True
    assert before["llm"]["json_mode"] == "auto"
    assert before["llm"]["repair_json"] is True
    assert before["llm"]["raw_preview_chars"] == 500

    response = client.post("/api/model-provider", json={"provider": "api"})
    assert response.status_code == 200
    assert response.json()["provider"] == "api"

    after = client.get("/api/status").json()
    assert after["llm"]["provider"] == "api"


def test_web_model_provider_rejects_unconfigured_api(tmp_path) -> None:
    client = TestClient(
        create_app(
            str(tmp_path / "test.db"),
            Settings(
                decision_llm_provider="local",
                api_llm_base_url="",
                api_llm_model="",
                api_llm_api_key="",
            ),
        )
    )

    response = client.post("/api/model-provider", json={"provider": "api"})

    assert response.status_code == 422
    assert "API model is not fully configured" in response.json()["detail"]
    assert client.get("/api/status").json()["llm"]["provider"] == "local"


def test_jobs_page_role_link_uses_source_url_and_apply_link_is_separate(tmp_path) -> None:
    db_path = tmp_path / "test.db"
    db = Database(db_path)
    db.init()
    source_url = "https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/"
    apply_url = "https://ac.ebis.ne.jp/tr_set.php?argument=ZMhPE4GP&ai=rgp_mno_005032"
    db.save_outcome(
        99,
        SearchOutcome(
            company="Rakuten",
            status="found_openings",
            checked_urls=[source_url],
            jobs=[
                JobOpening(
                    company="Rakuten",
                    title="夏の陣 短期インターンシップ",
                    location="Tokyo, Japan",
                    category="SE",
                    status="open",
                    source_url=source_url,
                    apply_url=apply_url,
                    evidence_text="インターンシップ 募集期間 エントリー Tokyo Japan Software Engineer",
                    confidence=0.95,
                )
            ],
        ),
    )
    client = TestClient(create_app(str(db_path), Settings()))

    response = client.get("/jobs")

    assert response.status_code == 200
    html = response.text
    assert f'href="{source_url}"' in html
    assert f'href="{escape(apply_url)}"' in html
    assert ">apply</a>" in html
