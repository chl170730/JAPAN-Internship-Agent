from __future__ import annotations

import asyncio

from app.core.db import Database
from app.core.decision import DecisionEngine
from app.core.models import FetchedPage, JobOpening, PageClassification, SearchResult, SelectedLink
from app.core.pipeline import InternshipSearchPipeline


class FakeSearch:
    async def search_many(self, queries, limit_per_query=5):
        return [
            SearchResult(
                title="Example Careers",
                url="https://example.com/careers/",
                snippet="Official recruiting page",
                provider="fake",
            )
        ]


class FakeFetcher:
    async def fetch(self, url):
        if url.endswith("/careers/"):
            return FetchedPage(
                url=url,
                final_url=url,
                title="Careers",
                text="Careers and internship programs",
                html='<a href="/careers/internship">Software Engineer Internship</a>',
                links=[],
            )
        return FetchedPage(
            url=url,
            final_url=url,
            title="Software Engineer Internship",
            text="Tokyo Japan internship software engineer Apply Python TypeScript",
            html="",
            links=[],
        )


class FakeDecision(DecisionEngine):
    async def generate_queries(self, company):
        from app.core.models import SearchQueryPlan

        return SearchQueryPlan(company_query=company, queries=[f"{company} careers internship"])

    async def rank_search_results(self, company, results):
        from app.core.models import SourceCandidate

        return [SourceCandidate(url=results[0].url, title=results[0].title, source_type="official_recruiting_page", confidence=0.9, reason="official")]

    async def classify_page(self, company, page):
        if page.final_url.endswith("/careers/"):
            return PageClassification(page_type="official_recruiting_home", should_continue=True, recommended_action="select_next_links", confidence=0.9)
        return PageClassification(page_type="job_detail", has_target_info=True, should_continue=False, recommended_action="extract_jobs", confidence=0.9)

    async def select_links(self, company, page, links):
        return [SelectedLink(url="https://example.com/careers/internship", score=0.9, reason="internship")]

    async def extract_jobs(self, company, page):
        return [
            JobOpening(
                company=company,
                title="Software Engineer Internship",
                location="Tokyo, Japan",
                category="SE",
                tags=["SE"],
                status="open",
                source_url=page.final_url,
                apply_url=page.final_url,
                summary="Internship",
                skills_requirements="Python, TypeScript",
                evidence_text=page.text,
                confidence=0.9,
            )
        ]


def test_resolve_confirm_and_crawl(tmp_path) -> None:
    asyncio.run(_run_resolve_confirm_and_crawl(tmp_path))


async def _run_resolve_confirm_and_crawl(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=FakeDecision(), search_client=FakeSearch(), fetcher=FakeFetcher())

    resolved = await pipeline.resolve_company("Example")
    assert resolved.status == "needs_confirmation"
    assert len(resolved.candidates) == 1

    source_id, outcome = await pipeline.confirm_and_crawl(resolved.session_id, 0)
    assert source_id > 0
    assert outcome.status == "found_openings"
    assert outcome.jobs[0].title == "Software Engineer Internship"
    assert outcome.debug_report.page_visits
    assert outcome.debug_report.link_decisions
    assert outcome.debug_report.job_candidates[0].accepted
    assert db.stats()["total_jobs"] == 1

    runs = db.recent_runs(limit=1)
    assert runs[0]["page_visit_count"] == 2
    assert runs[0]["job_candidate_count"] == 1
    debug_run = db.get_run(runs[0]["id"])
    assert debug_run is not None
    assert debug_run["debug"]["why_no_jobs"].startswith("Found 1 verified")
    assert len(debug_run["page_visits"]) == 2
