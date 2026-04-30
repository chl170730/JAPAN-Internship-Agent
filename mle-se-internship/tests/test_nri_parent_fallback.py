from __future__ import annotations

import asyncio

from app.core.db import Database
from app.core.decision import DecisionEngine
from app.core.models import ExtractedLink, FetchedPage, PageClassification, SelectedLink
from app.core.pipeline import InternshipSearchPipeline, _expanded_start_candidates


NRI_INDEX_TEXT = """
2028年卒向け採用サイト インターンシップ情報 VIEW MORE
CONSULTING 経営戦略コンサルティングコース 現場のコンサルタントとチームで議論を重ねる
応募受付期間 2026.4.1（水）～2026.5.27（水）正午締切
IT SOLUTION ITソリューションコース 実際の現場で、ITを活用したサービス検討や課題解決に挑む
応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 開催期間 東京 プログラミング
DX EXPERT DXエキスパートコース エンジニアリング／データサイエンスを駆使して、新たなビジネスを創出する
応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 東京 横浜 AI データサイエンス
SECURITY セキュリティコース サイバーセキュリティの最前線で、自分の力で社会を守る
応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 セキュリティ
"""


class NriParentFetcher:
    async def fetch(self, url):
        if url.endswith("/contents/internship/"):
            return FetchedPage(url=url, final_url=url, status="fetch_failed", error="404 parent path")
        return FetchedPage(
            url=url,
            final_url=url,
            title="NRI RECRUIT 2028",
            text=NRI_INDEX_TEXT,
            html="<main>No anchor links in this fixture</main>",
            links=[],
        )


class NriParentDecision(DecisionEngine):
    async def classify_page(self, company, page):
        return PageClassification(
            page_type="internship_program",
            has_target_info=True,
            should_continue=True,
            confidence=0.9,
            evidence_text=page.text[:240],
            recommended_action="select_next_links",
        )

    async def select_links(self, company, page, links):
        return []


class NriCorporateCareerFetcher:
    async def fetch(self, url):
        if url == "https://www.nri.com/jp/career.html":
            return FetchedPage(
                url=url,
                final_url=url,
                title="採用情報 | NRIトップ | 野村総合研究所(NRI)",
                text="採用情報 2028年新卒採用サイト 夏期インターンシップ募集開始しました。",
                links=[
                    ExtractedLink(
                        url="https://working.nri.co.jp/recruit/2028/",
                        text="2028年新卒採用サイト 夏期インターンシップ募集開始しました。",
                    )
                ],
            )
        return FetchedPage(
            url=url,
            final_url=url,
            title="NRI RECRUIT 2028",
            text=NRI_INDEX_TEXT,
            html="<main>No anchor links in this fixture</main>",
            links=[],
        )


class NriCorporateCareerDecision(DecisionEngine):
    async def classify_page(self, company, page):
        if page.final_url == "https://www.nri.com/jp/career.html":
            return PageClassification(
                page_type="official_recruiting_home",
                should_continue=True,
                confidence=0.9,
                evidence_text=page.text,
                recommended_action="select_next_links",
            )
        return PageClassification(
            page_type="internship_program",
            has_target_info=True,
            should_continue=True,
            confidence=0.9,
            evidence_text=page.text[:240],
            recommended_action="select_next_links",
        )

    async def select_links(self, company, page, links):
        if page.final_url == "https://www.nri.com/jp/career.html":
            return [
                SelectedLink(
                    url="https://working.nri.co.jp/recruit/2028/",
                    score=0.95,
                    reason="official 2028 new graduate internship recruiting site",
                )
            ]
        return []


class NriGenericRecruitFetcher:
    async def fetch(self, url):
        if url == "https://working.nri.co.jp/recruit/":
            return FetchedPage(
                url=url,
                final_url=url,
                title="野村総合研究所（ＮＲＩ）の新卒向け総合案内サイト",
                text=(
                    "RECRUIT ITソリューション アプリケーションエンジニア テクニカルエンジニア "
                    "セキュリティスペシャリスト 2026.4.1 2028年卒向け採用サイトをオープンしました。"
                ),
                links=[
                    ExtractedLink(
                        url="https://working.nri.co.jp/recruit/special/workinlife/",
                        text="社長メッセージ NRIを志望する皆さんへ",
                    ),
                    ExtractedLink(
                        url="https://working.nri.co.jp/recruit/2028/",
                        text="2026.4.1 2028年卒向け採用サイトをオープンしました。",
                    ),
                    ExtractedLink(
                        url="https://working.nri.co.jp/recruit/special/people_culture/people_culture_04.html",
                        text="PEOPLE & CULTURE アプリケーションエンジニア VIEW MORE",
                    ),
                ],
            )
        return FetchedPage(
            url=url,
            final_url=url,
            title="NRI RECRUIT 2028",
            text=NRI_INDEX_TEXT,
            html="<main>No anchor links in this fixture</main>",
            links=[],
        )


class NriGenericRecruitDecision(DecisionEngine):
    async def classify_page(self, company, page):
        if page.final_url == "https://working.nri.co.jp/recruit/":
            return PageClassification(
                page_type="job_list",
                has_target_info=True,
                should_continue=True,
                confidence=0.68,
                evidence_text=page.text[:240],
                recommended_action="extract_jobs",
            )
        return PageClassification(
            page_type="internship_program",
            has_target_info=True,
            should_continue=True,
            confidence=0.9,
            evidence_text=page.text[:240],
            recommended_action="select_next_links",
        )

    async def select_links(self, company, page, links):
        return []

    async def extract_jobs(self, company, page):
        return []


def test_internship_parent_url_expands_to_cohort_root() -> None:
    candidates, notes = _expanded_start_candidates("https://working.nri.co.jp/recruit/2028/contents/internship/")

    assert [candidate.url for candidate in candidates] == [
        "https://working.nri.co.jp/recruit/2028/contents/internship/",
        "https://working.nri.co.jp/recruit/2028/",
    ]
    assert "cohort root fallback from internship path" in notes[0]


def test_parent_internship_url_falls_back_to_root_and_course_index(tmp_path) -> None:
    asyncio.run(_run_parent_internship_url_falls_back_to_root_and_course_index(tmp_path))


async def _run_parent_internship_url_falls_back_to_root_and_course_index(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=NriParentDecision(), fetcher=NriParentFetcher())

    outcome = await pipeline.search_company_jobs(
        "野村総合研究所 (NRI)",
        "https://working.nri.co.jp/recruit/2028/contents/internship/",
    )

    assert outcome.status == "found_openings"
    assert outcome.checked_urls[:2] == [
        "https://working.nri.co.jp/recruit/2028/contents/internship/",
        "https://working.nri.co.jp/recruit/2028/",
    ]
    assert sorted(job.title for job in outcome.jobs) == ["DXエキスパートコース", "ITソリューションコース", "セキュリティコース"]
    assert any("expanded_start_url" in note for note in outcome.debug_report.verifier_notes)
    assert any("course_index_fallback_used" in note for note in outcome.debug_report.verifier_notes)
    assert any(candidate.title == "経営戦略コンサルティングコース" and not candidate.accepted for candidate in outcome.debug_report.job_candidates)


def test_generic_nri_recruit_home_self_recovers_to_2028_cohort_site(tmp_path) -> None:
    asyncio.run(_run_generic_nri_recruit_home_self_recovers_to_2028_cohort_site(tmp_path))


async def _run_generic_nri_recruit_home_self_recovers_to_2028_cohort_site(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=NriGenericRecruitDecision(), fetcher=NriGenericRecruitFetcher())

    outcome = await pipeline.search_company_jobs("野村総合研究所 (NRI)", "https://working.nri.co.jp/recruit/")

    assert outcome.status == "found_openings"
    assert outcome.checked_urls[:2] == [
        "https://working.nri.co.jp/recruit/",
        "https://working.nri.co.jp/recruit/2028/",
    ]
    assert sorted(job.title for job in outcome.jobs) == ["DXエキスパートコース", "ITソリューションコース", "セキュリティコース"]
    assert any(attempt.action == "enqueue_recovery_links" for attempt in outcome.debug_report.retry_attempts)
    assert any(event.event_type == "self_recovery_queued" and event.to_url.endswith("/recruit/2028/") for event in outcome.debug_report.frontier_events)
    assert any("course_index_fallback_used" in note for note in outcome.debug_report.verifier_notes)
    assert any(candidate.title == "経営戦略コンサルティングコース" and not candidate.accepted for candidate in outcome.debug_report.job_candidates)


def test_nri_corporate_career_page_can_bridge_to_working_recruit_site(tmp_path) -> None:
    asyncio.run(_run_nri_corporate_career_page_can_bridge_to_working_recruit_site(tmp_path))


async def _run_nri_corporate_career_page_can_bridge_to_working_recruit_site(tmp_path) -> None:
    db = Database(tmp_path / "test.db")
    db.init()
    pipeline = InternshipSearchPipeline(db, decisions=NriCorporateCareerDecision(), fetcher=NriCorporateCareerFetcher())

    outcome = await pipeline.search_company_jobs("野村総合研究所 (NRI)", "https://www.nri.com/jp/career.html")

    assert outcome.status == "found_openings"
    assert outcome.checked_urls[:2] == [
        "https://www.nri.com/jp/career.html",
        "https://working.nri.co.jp/recruit/2028/",
    ]
    assert sorted(job.title for job in outcome.jobs) == ["DXエキスパートコース", "ITソリューションコース", "セキュリティコース"]
