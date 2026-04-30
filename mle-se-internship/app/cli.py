from __future__ import annotations

import argparse
import asyncio
import json
from datetime import date

import uvicorn

from app.core.config import get_settings
from app.core.audit import audit_existing_jobs
from app.core.db import Database
from app.core.digest import build_page_digest
from app.core.fetcher import PageFetcher
from app.core.fixture_probe import probe_fixture
from app.core.llm_health import check_llm_health
from app.core.llm_probe import probe_url
from app.core.pipeline import InternshipSearchPipeline, pipeline_status
from app.core.report import generate_report
from app.web.app import create_app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Japan internship frontier agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("init-db", help="Initialize SQLite tables")
    subparsers.add_parser("stats", help="Show database stats")
    subparsers.add_parser("status", help="Show pipeline/runtime status")
    subparsers.add_parser("agent-status", help="Alias for status")
    subparsers.add_parser("graph-status", help="Compatibility alias; this project no longer uses ReAct as the main path")
    subparsers.add_parser("collect", help="Refresh all confirmed enabled sources")
    runs = subparsers.add_parser("runs", help="Show recent crawl runs")
    runs.add_argument("--limit", type=int, default=10)

    debug_run = subparsers.add_parser("debug-run", help="Show a structured crawl debug report")
    debug_run.add_argument("run_id", type=int)

    audit = subparsers.add_parser("audit-jobs", help="Re-run the evidence verifier against stored jobs")
    audit.add_argument("--prune", action="store_true", help="Delete stored jobs rejected by the verifier")

    reset = subparsers.add_parser("reset-db", help="Clear all local database state")
    reset.add_argument("--confirm-clear-database", action="store_true")

    resolve = subparsers.add_parser("resolve", help="Search candidate official recruiting URLs for a company")
    resolve.add_argument("company")
    resolve.add_argument("--force", action="store_true")

    confirm = subparsers.add_parser("confirm", help="Confirm one candidate from a resolve session and crawl it")
    confirm.add_argument("session_id", type=int)
    confirm.add_argument("candidate_index", type=int)

    crawl = subparsers.add_parser("crawl-source", help="Refresh one confirmed source by source id")
    crawl.add_argument("source_id", type=int)

    subparsers.add_parser("seed-test-sources", help="Seed 5 official company URLs for smoke testing")

    probe_digest = subparsers.add_parser("probe-digest", help="Fetch a URL and print the PageDigest used by the agent")
    probe_digest.add_argument("url")

    replay = subparsers.add_parser("replay-run", help="Replay the source associated with a previous run")
    replay.add_argument("run_id", type=int)

    probe = subparsers.add_parser("llm-probe-url", help="Compare local LLM and API LLM decisions on one fetched URL")
    probe.add_argument("url")
    probe.add_argument("--company", default="Rakuten")
    probe.add_argument("--provider", choices=["local", "api", "both"], default="both")

    fixture_probe = subparsers.add_parser("llm-fixture-probe", help="Test LLM JSON contract against a saved crawler-output fixture")
    fixture_probe.add_argument("fixture", help="Fixture name such as rakuten, or path to a fixture JSON file")
    fixture_probe.add_argument("--provider", choices=["local", "api"], default="local")
    fixture_probe.add_argument("--allow-repair", action="store_true", help="Allow JSON repair to count as passing")

    llm_health = subparsers.add_parser("llm-health", help="Check whether the configured LLM endpoint is reachable and can return minimal JSON")
    llm_health.add_argument("--provider", choices=["local", "api"], default="local")

    report = subparsers.add_parser("report", help="Generate markdown report")
    report.add_argument("--date", default="")

    serve = subparsers.add_parser("serve", help="Start local web app")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8013)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    settings = get_settings()
    db = Database(settings.db_path)
    db.init()
    pipeline = InternshipSearchPipeline(db, settings)

    if args.command == "init-db":
        print(f"Initialized database at {settings.db_path}")
        return
    if args.command == "stats":
        print(db.stats())
        return
    if args.command in {"status", "agent-status", "graph-status"}:
        print(pipeline_status(settings))
        return
    if args.command == "runs":
        print(json.dumps(db.recent_runs(limit=args.limit), ensure_ascii=False, indent=2))
        return
    if args.command == "debug-run":
        run = db.get_run(args.run_id)
        print(json.dumps(run or {"error": "run not found"}, ensure_ascii=False, indent=2))
        return
    if args.command == "audit-jobs":
        print(json.dumps(audit_existing_jobs(db, prune=args.prune), ensure_ascii=False, indent=2))
        return
    if args.command == "reset-db":
        if not args.confirm_clear_database:
            print("Refusing to clear database without --confirm-clear-database")
            return
        print(db.reset())
        return
    if args.command == "resolve":
        outcome = asyncio.run(pipeline.resolve_company(args.company, force=args.force))
        print(outcome.model_dump())
        return
    if args.command == "confirm":
        source_id, outcome = asyncio.run(pipeline.confirm_and_crawl(args.session_id, args.candidate_index))
        print({"source_id": source_id, **outcome.model_dump()})
        return
    if args.command == "crawl-source":
        outcome = asyncio.run(pipeline.crawl_source(args.source_id))
        print(outcome.model_dump())
        return
    if args.command == "seed-test-sources":
        print({"source_ids": db.seed_test_sources()})
        return
    if args.command == "probe-digest":
        async def _probe():
            page = await PageFetcher(settings).fetch(args.url)
            digest = build_page_digest(page, settings)
            return {"page": page.model_dump(exclude={"html"}), "digest": digest.model_dump()}

        print(json.dumps(asyncio.run(_probe()), ensure_ascii=False, indent=2))
        return
    if args.command == "replay-run":
        run = db.get_run(args.run_id)
        if not run or not run.get("source_id"):
            print({"error": "run not found or has no source_id"})
            return
        outcome = asyncio.run(pipeline.crawl_source(int(run["source_id"])))
        print(outcome.model_dump())
        return
    if args.command == "llm-probe-url":
        providers = ["local", "api"] if args.provider == "both" else [args.provider]
        print(json.dumps(asyncio.run(probe_url(args.company, args.url, providers=providers, settings=settings)), ensure_ascii=False, indent=2))
        return
    if args.command == "llm-fixture-probe":
        print(json.dumps(asyncio.run(probe_fixture(args.fixture, provider=args.provider, settings=settings, strict_json=not args.allow_repair)), ensure_ascii=False, indent=2))
        return
    if args.command == "llm-health":
        print(json.dumps(asyncio.run(check_llm_health(provider=args.provider, settings=settings)), ensure_ascii=False, indent=2))
        return
    if args.command == "collect":
        print(asyncio.run(pipeline.collect_enabled_sources()))
        return
    if args.command == "report":
        report_date = date.fromisoformat(args.date) if args.date else None
        print(generate_report(db, report_date=report_date))
        return
    if args.command == "serve":
        uvicorn.run(create_app(settings.db_path), host=args.host, port=args.port)
        return


if __name__ == "__main__":
    main()
