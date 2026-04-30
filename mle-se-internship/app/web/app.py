from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.pipeline import InternshipSearchPipeline, pipeline_status


class ResolvePayload(BaseModel):
    company: str = Field(min_length=1)
    force: bool = False


class ConfirmPayload(BaseModel):
    session_id: int
    candidate_index: int


class ModelProviderPayload(BaseModel):
    provider: str


def create_app(db_path: str | None = None, settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override or get_settings()
    db = Database(db_path or settings.db_path)
    db.init()
    templates = Jinja2Templates(directory=str(Path(__file__).with_name("templates")))
    app = FastAPI(title="Japan Internship Frontier Agent")
    app.state.decision_llm_provider = _coerce_model_provider(settings.decision_llm_provider)

    def active_settings():
        return replace(settings, decision_llm_provider=app.state.decision_llm_provider)

    def build_pipeline() -> InternshipSearchPipeline:
        return InternshipSearchPipeline(db, active_settings())

    @app.get("/")
    def root() -> RedirectResponse:
        return RedirectResponse(url="/companies", status_code=303)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/companies", response_class=HTMLResponse)
    def companies(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "companies.html",
            {
                "request": request,
                "sources": db.list_sources(),
                "runs": db.recent_runs(limit=10),
                "stats": db.stats(),
                "status": pipeline_status(active_settings()),
            },
        )

    @app.get("/jobs", response_class=HTMLResponse)
    def jobs(
        request: Request,
        q: str = Query(default=""),
        status: str = Query(default=""),
        category: str = Query(default=""),
        company: str = Query(default=""),
    ) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "jobs.html",
            {
                "request": request,
                "jobs": db.list_jobs(query=q, status=status, category=category, company=company),
                "stats": db.stats(),
                "filters": {"q": q, "status": status, "category": category, "company": company},
            },
        )

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_detail(request: Request, run_id: int) -> HTMLResponse:
        run = db.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail="run not found")
        return templates.TemplateResponse(request, "run.html", {"request": request, "run": run})

    @app.post("/api/resolve")
    async def resolve(payload: ResolvePayload) -> dict[str, object]:
        pipeline = build_pipeline()
        outcome = await pipeline.resolve_company(payload.company, force=payload.force)
        return {"status": "ok", "outcome": outcome.model_dump()}

    @app.post("/api/confirm")
    async def confirm(payload: ConfirmPayload) -> dict[str, object]:
        pipeline = build_pipeline()
        try:
            source_id, outcome = await pipeline.confirm_and_crawl(payload.session_id, payload.candidate_index)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {"status": "ok", "source_id": source_id, "outcome": outcome.model_dump()}

    @app.post("/api/sources/{source_id}/refresh")
    async def refresh_source(source_id: int) -> dict[str, object]:
        pipeline = build_pipeline()
        try:
            outcome = await pipeline.crawl_source(source_id)
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"status": "ok", "outcome": outcome.model_dump()}

    @app.post("/api/sources/{source_id}/toggle")
    def toggle_source(source_id: int) -> dict[str, object]:
        source = db.get_source(source_id)
        if not source:
            raise HTTPException(status_code=404, detail="source not found")
        db.set_source_enabled(source_id, not bool(source["enabled"]))
        return {"status": "ok"}

    @app.delete("/api/sources/{source_id}")
    def delete_source(source_id: int) -> dict[str, object]:
        db.delete_source(source_id)
        return {"status": "ok"}

    @app.post("/api/collect")
    async def collect() -> dict[str, object]:
        pipeline = build_pipeline()
        return {"status": "ok", "result": await pipeline.collect_enabled_sources()}

    @app.get("/api/status")
    def status() -> dict[str, object]:
        return pipeline_status(active_settings())

    @app.get("/api/model-provider")
    def get_model_provider() -> dict[str, object]:
        return {"status": "ok", "provider": app.state.decision_llm_provider, "pipeline": pipeline_status(active_settings())}

    @app.post("/api/model-provider")
    def set_model_provider(payload: ModelProviderPayload) -> dict[str, object]:
        provider = _coerce_model_provider(payload.provider)
        if provider == "api" and not (settings.api_llm_base_url and settings.api_llm_model and settings.api_llm_api_key):
            raise HTTPException(status_code=422, detail="API model is not fully configured. Set API_LLM_BASE_URL, API_LLM_MODEL, and API_LLM_API_KEY in .env.")
        app.state.decision_llm_provider = provider
        return {"status": "ok", "provider": provider, "pipeline": pipeline_status(active_settings())}

    return app


def _coerce_model_provider(provider: str) -> str:
    normalized = (provider or "local").strip().lower()
    return "api" if normalized == "api" else "local"
