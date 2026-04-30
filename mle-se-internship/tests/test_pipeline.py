from __future__ import annotations

import asyncio

from app.core.db import Database
from app.core.decision import DecisionEngine
from app.core.models import ExtractedLink, FetchedPage, JobOpening, PageClassification, SearchOutcome, SearchResult, SelectedLink
from app.core.pipeline import InternshipSearchPipeline, _dedupe_jobs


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


class MixedIndexFetcher:
    async def fetch(self, url):
        if url.endswith("/recruit_engineer/"):
            return FetchedPage(
                url=url,
                final_url=url,
                title="エンジニア職 | 新卒採用",
                text="2028年入社向け 夏のインターンシップ 募集期間 2027年入社向け 募集終了しました。",
                links=[
                    ExtractedLink(
                        url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                        text="Rakuten TECH Camp詳細はこちら",
                    )
                ],
            )
        return FetchedPage(
            url=url,
            final_url=url,
            title="Rakuten TECH Camp 2026（長期インターンシップ）",
            text="Tokyo Japan 長期インターンシップ Software Engineer 募集期間 エントリー Python TypeScript",
            links=[],
        )


class MixedIndexDecision(DecisionEngine):
    async def classify_page(self, company, page):
        return PageClassification(page_type="job_detail", has_target_info=True, should_continue=False, recommended_action="extract_jobs", confidence=0.9)

    async def select_links(self, company, page, links):
        return [SelectedLink(url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/", score=0.95, reason="event detail")]

    async def extract_jobs(self, company, page):
        if page.final_url.endswith("/recruit_engineer/"):
            return [
                JobOpening(
                    company=company,
                    title="採用情報",
                    location="Japan",
                    category="SE",
                    tags=["SE"],
                    status="closed",
                    source_url=page.final_url,
                    apply_url=page.final_url,
                    summary="Generic mixed recruiting page",
                    evidence_text=page.text,
                    confidence=0.5,
                )
            ]
        return [
            JobOpening(
                company=company,
                title="Rakuten TECH Camp 2026（長期インターンシップ）",
                location="Tokyo, Japan",
                category="SE",
                tags=["SE"],
                status="open",
                source_url=page.final_url,
                apply_url=page.final_url,
                summary="Engineering internship",
                skills_requirements="Python, TypeScript",
                evidence_text=page.text,
                confidence=0.9,
            )
        ]


class InternshipProgramDetailFetcher:
    async def fetch(self, url):
        if url.endswith("/recruit_engineer/"):
            return FetchedPage(
                url=url,
                final_url=url,
                title="エンジニア職 | 新卒採用",
                text="2028年入社向け 夏のインターンシップを2種類ご用意しています。",
                links=[
                    ExtractedLink(
                        url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                        text="エンジニア職 募集中 Rakuten TECH Camp 2028年入社向け 長期インターンシップ",
                    )
                ],
            )
        return FetchedPage(
            url=url,
            final_url=url,
            title="Rakuten TECH Camp",
            text="Rakuten TECH Camp 2026 2028卒 長期インターンシップ Tokyo Japan Software Engineer AI/ML Engineer 募集期間 エントリー Python",
            links=[],
        )


class InternshipProgramDetailDecision(DecisionEngine):
    async def classify_page(self, company, page):
        return PageClassification(
            page_type="internship_program",
            has_target_info=True,
            should_continue=True,
            recommended_action="select_next_links",
            confidence=0.9,
            evidence_text=page.text[:240],
        )

    async def select_links(self, company, page, links):
        if page.final_url.endswith("/recruit_engineer/"):
            return [
                SelectedLink(
                    url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                    score=0.95,
                    reason="event detail",
                )
            ]
        return []

    async def extract_jobs(self, company, page):
        if not page.final_url.endswith("/rakuten-tech-camp-2028joiners/"):
            return []
        return [
            JobOpening(
                company=company,
                title="Rakuten TECH Camp 2026（長期インターンシップ）",
                location="Tokyo, Japan",
                category="MLE",
                tags=["MLE", "SE"],
                status="open",
                source_url=page.final_url,
                apply_url=page.final_url,
                summary="Long-term engineering internship",
                skills_requirements="Python, AI/ML",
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


def test_rejected_job_detail_candidate_does_not_stop_link_frontier(tmp_path) -> None:
    asyncio.run(_run_rejected_job_detail_candidate_does_not_stop_link_frontier(tmp_path))


async def _run_rejected_job_detail_candidate_does_not_stop_link_frontier(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=MixedIndexDecision(), fetcher=MixedIndexFetcher())

    outcome = await pipeline.search_company_jobs("Rakuten", "https://corp.example.co.jp/careers/graduates/recruit_engineer/")

    assert outcome.status == "found_openings"
    assert outcome.checked_urls == [
        "https://corp.example.co.jp/careers/graduates/recruit_engineer/",
        "https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
    ]
    assert outcome.jobs[0].title == "Rakuten TECH Camp 2026（長期インターンシップ）"
    assert any(not candidate.accepted and candidate.title == "採用情報" for candidate in outcome.debug_report.job_candidates)


def test_internship_program_detail_pages_are_extracted_and_can_still_continue(tmp_path) -> None:
    asyncio.run(_run_internship_program_detail_pages_are_extracted_and_can_still_continue(tmp_path))


async def _run_internship_program_detail_pages_are_extracted_and_can_still_continue(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=InternshipProgramDetailDecision(), fetcher=InternshipProgramDetailFetcher())

    outcome = await pipeline.search_company_jobs("Rakuten", "https://corp.example.co.jp/careers/graduates/recruit_engineer/")

    assert outcome.status == "found_openings"
    assert outcome.checked_urls == [
        "https://corp.example.co.jp/careers/graduates/recruit_engineer/",
        "https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
    ]
    assert outcome.jobs[0].title == "Rakuten TECH Camp 2026（長期インターンシップ）"
    assert any(candidate.accepted and candidate.title == "Rakuten TECH Camp 2026（長期インターンシップ）" for candidate in outcome.debug_report.job_candidates)


def test_dedupe_keeps_distinct_jobs_that_share_generic_apply_tracking_url() -> None:
    shared_apply = "https://ac.ebis.ne.jp/tr_set.php?argument=ZMhPE4GP&ai=rgp_mno_005032"
    jobs = [
        JobOpening(
            company="Rakuten",
            title="夏の陣 短期インターンシップ",
            location="Tokyo, Japan",
            category="SE",
            status="open",
            source_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
            apply_url=shared_apply,
            evidence_text="インターンシップ 募集期間 エントリー Tokyo Japan Software Engineer",
            confidence=0.95,
        ),
        JobOpening(
            company="Rakuten",
            title="Rakuten TECH Camp 長期インターンシップ",
            location="Tokyo, Japan",
            category="SE",
            status="open",
            source_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
            apply_url=shared_apply,
            evidence_text="長期インターンシップ 募集期間 エントリー Tokyo Japan Software Engineer",
            confidence=0.95,
        ),
    ]

    assert [job.title for job in _dedupe_jobs(jobs)] == [
        "夏の陣 短期インターンシップ",
        "Rakuten TECH Camp 長期インターンシップ",
    ]


def test_database_keeps_distinct_jobs_that_share_generic_apply_tracking_url(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    shared_apply = "https://ac.ebis.ne.jp/tr_set.php?argument=ZMhPE4GP&ai=rgp_mno_005032"
    outcome = SearchOutcome(
        company="Rakuten",
        status="found_openings",
        checked_urls=["https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/"],
        jobs=[
            JobOpening(
                company="Rakuten",
                title="夏の陣 短期インターンシップ",
                location="Tokyo, Japan",
                category="SE",
                status="open",
                source_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
                apply_url=shared_apply,
                evidence_text="インターンシップ 募集期間 エントリー Tokyo Japan Software Engineer",
                confidence=0.95,
            ),
            JobOpening(
                company="Rakuten",
                title="Rakuten TECH Camp 長期インターンシップ",
                location="Tokyo, Japan",
                category="SE",
                status="open",
                source_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
                apply_url=shared_apply,
                evidence_text="長期インターンシップ 募集期間 エントリー Tokyo Japan Software Engineer",
                confidence=0.95,
            ),
        ],
    )

    db.save_outcome(99, outcome)

    saved = db.list_jobs(company="Rakuten")
    assert sorted(job["title"] for job in saved) == ["Rakuten TECH Camp 長期インターンシップ", "夏の陣 短期インターンシップ"]
