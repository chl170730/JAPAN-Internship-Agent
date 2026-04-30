from __future__ import annotations

import asyncio

from app.core.config import Settings
from app.core.decision import DecisionEngine
from app.core.digest import build_page_digest
from app.core.fetcher import PageFetcher
from app.core.models import CrawlCandidate, EvidenceItem, FetchedPage, PageVisitTrace
from app.core.pipeline import _decide_outcome, _plan_retry_attempts
from app.core.scorer import EvidenceScorer


def test_page_digest_removes_noise_and_keeps_internship_cards() -> None:
    html = """
    <html><head><title>Rakuten Engineers</title><script>var noisy = true;</script></head>
    <body>
      <header>採用情報 企業情報 IR ニュース</header>
      <nav><a href="/careers/">採用情報</a><a href="/ir/">IR</a></nav>
      <main>
        <section class="card">
          <h2>夏の陣</h2>
          <p>2028年入社向け 短期インターンシップ エンジニア 募集中 募集期間 エントリーはこちら 東京</p>
          <a href="/corp/careers/graduates/event/natsunojin-2028joiners/">詳細はこちら</a>
        </section>
        <section class="card">
          <h2>Rakuten TECH Camp</h2>
          <p>2028年入社向け 長期インターンシップ Software Engineer AI/ML Engineer 募集期間 東京</p>
          <a href="/corp/careers/graduates/event/rakuten-tech-camp-2028joiners/">詳細はこちら</a>
        </section>
      </main>
      <footer>privacy terms cookie</footer>
    </body></html>
    """
    page = FetchedPage(
        url="https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
        final_url="https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
        title="Rakuten Engineers",
        text="Rakuten Engineers 夏の陣 Rakuten TECH Camp 2028年入社向け 短期インターンシップ 長期インターンシップ エンジニア 募集中 東京",
        html=html,
    )

    digest = build_page_digest(page, Settings(digest_top_blocks=4, digest_top_links=10))

    headings = [block.heading for block in digest.high_signal_blocks]
    urls = [link.url for link in digest.candidate_links]
    assert any("夏の陣" in heading or "夏の陣" in block.text for heading, block in zip(headings, digest.high_signal_blocks))
    assert any("Rakuten TECH Camp" in heading or "Rakuten TECH Camp" in block.text for heading, block in zip(headings, digest.high_signal_blocks))
    assert "https://global.rakuten.com/corp/careers/graduates/event/natsunojin-2028joiners/" in urls
    assert "https://global.rakuten.com/corp/careers/graduates/event/rakuten-tech-camp-2028joiners/" in urls
    assert any("header" in item for item in digest.noise_removed)
    assert any("footer" in item for item in digest.noise_removed)


def test_evidence_scorer_prioritizes_technical_internships_over_noise() -> None:
    scorer = EvidenceScorer()

    tech = scorer.score_text("PFN Internship 2028 Tokyo Otemachi Machine Learning Engineer 募集期間 応募")
    noise = scorer.score_text("社員インタビュー 福利厚生 culture video gallery")

    assert tech.score > 0.75
    assert "internship signal" in tech.reasons
    assert tech.score > noise.score
    assert noise.noise is True


def test_outcome_decider_distinguishes_technical_incomplete_and_strong_no_opening() -> None:
    technical = _decide_outcome(
        jobs=[],
        evidence=[],
        frontier_left=[],
        job_candidates=[],
        page_visits=[],
        digests=[],
        errors=["Stopped after 180s company crawl limit."],
    )
    strong_no = _decide_outcome(
        jobs=[],
        evidence=[EvidenceItem(url="https://example.co.jp/recruit/", text="現在募集はありません", kind="no_openings")],
        frontier_left=[],
        job_candidates=[],
        page_visits=[PageVisitTrace(url="https://example.co.jp/recruit/", page_type="no_openings")],
        digests=[],
        errors=[],
    )

    assert technical[0] == "technical_incomplete"
    assert strong_no[0] == "strong_no_opening"


def test_retry_controller_plans_detail_retry_when_frontier_remains() -> None:
    attempts = _plan_retry_attempts(
        status="recruiting_page_found_need_detail_retry",
        frontier_left=[
            CrawlCandidate(
                url="https://global.rakuten.com/corp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                priority=0.95,
            )
        ],
        digests=[],
        errors=[],
        max_attempts=3,
    )

    assert attempts
    assert attempts[0].action == "detail_first_retry"
    assert "rakuten-tech-camp" in attempts[0].queued_urls[0]


def test_recruiting_page_with_login_nav_is_not_login_required() -> None:
    page = PageFetcher()._page_from_html(
        "https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
        "https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
        200,
        """
        <html><title>Rakuten Engineer Recruiting</title><body>
        <a href="/login">Login</a><a href="/signin">Sign in</a>
        <main>
          <h1>エンジニア新卒採用</h1>
          <section><h2>Rakuten TECH Camp</h2>
          <p>2028年入社向け 長期インターンシップ エンジニア 募集中 東京</p></section>
        </main>
        </body></html>
        """,
    )

    assert page.status == "ok"


def test_mercari_open_positions_link_beats_tech_stack_link() -> None:
    async def run() -> None:
        page = FetchedPage(
            url="https://careers.mercari.com/en/new-graduates/",
            final_url="https://careers.mercari.com/en/new-graduates/",
            title="New Graduates",
            text=(
                "If you’re interested in working with us, please apply for pre-entry or an internship position. "
                "See open positions. Engineering positions technical test information is available here. Tokyo Japan."
            ),
            html="""
            <main>
              <section><h2>New Graduate Recruitment at Mercari</h2>
              <p>If you’re interested in working with us, please apply for pre-entry or an internship position.</p>
              <a href="/en/jobs/?employment_type=internships+new-graduate-hiring">See open positions</a></section>
              <section><h2>Q. What is the technical test like?</h2>
              <p>Information on the tech stacks used at Mercari Group is available here.</p>
              <a href="https://engineering.mercari.com/technology-stack/">here</a></section>
            </main>
            """,
        )
        digest = build_page_digest(page, Settings(digest_top_blocks=8, digest_top_links=10))
        selected = await DecisionEngine(Settings()).select_digest_links("Mercari", page, digest)

        assert selected
        assert "employment_type=internships" in selected[0].url
        assert selected[0].score > 0.55

    asyncio.run(run())


def test_nri_technical_courses_rank_above_consulting() -> None:
    async def run() -> None:
        html = """
        <main>
          <section class="course"><h2>CONSULTING 経営戦略コンサルティングコース</h2>
            <p>現場のコンサルタントとチームで議論を重ね、経営課題の解決に挑む VIEW MORE 応募受付期間 2026.4.1 東京</p>
            <a href="/recruit/2028/contents/internship/consulting/">VIEW MORE</a></section>
          <section class="course"><h2>IT SOLUTION ITソリューションコース</h2>
            <p>実際の現場で、ITを活用したサービス検討や課題解決に挑む VIEW MORE 応募受付期間 2026.4.1 東京</p>
            <a href="/recruit/2028/contents/internship/it/">VIEW MORE</a></section>
          <section class="course"><h2>DX EXPERT DXエキスパートコース</h2>
            <p>エンジニアリングを駆使して、新たなビジネスを創出する VIEW MORE 応募受付期間 2026.4.1 東京</p>
            <a href="/recruit/2028/contents/internship/dx/">VIEW MORE</a></section>
          <section class="course"><h2>SECURITY セキュリティコース</h2>
            <p>サイバーセキュリティの最前線で、自分の力で社会を守る VIEW MORE 応募受付期間 2026.4.1 東京</p>
            <a href="/recruit/2028/contents/internship/security/">VIEW MORE</a></section>
        </main>
        """
        page = FetchedPage(
            url="https://working.nri.co.jp/recruit/2028/",
            final_url="https://working.nri.co.jp/recruit/2028/",
            title="NRI RECRUIT 2028",
            text="INTERNSHIP インターンシップ情報 IT SOLUTION DX EXPERT SECURITY CONSULTING 応募受付期間 東京",
            html=html,
        )
        digest = build_page_digest(page, Settings(digest_top_blocks=8, digest_top_links=10))
        selected = await DecisionEngine(Settings()).select_digest_links("NRI", page, digest)
        urls = [item.url for item in selected[:3]]

        assert any(url.endswith("/it/") for url in urls)
        assert any(url.endswith("/dx/") for url in urls)
        assert any(url.endswith("/security/") for url in urls)
        assert not selected[0].url.endswith("/consulting/")

    asyncio.run(run())


def test_digest_extraction_splits_rakuten_program_cards() -> None:
    async def run() -> None:
        page = FetchedPage(
            url="https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
            final_url="https://global.rakuten.com/corp/careers/graduates/recruit_engineer/",
            title="Rakuten Engineer Recruiting",
            text="Rakuten TECH Camp 夏の陣 2028年入社向け インターンシップ エンジニア 募集期間 エントリーはこちら 東京",
            html="""
            <main>
              <section class="card"><h2>夏の陣</h2>
              <p>2028年入社向け 短期インターンシップ エンジニア 募集期間 エントリーはこちら 東京</p>
              <a href="/corp/careers/graduates/event/natsunojin-2028joiners/">詳細はこちら</a></section>
              <section class="card"><h2>Rakuten TECH Camp</h2>
              <p>2028年入社向け 長期インターンシップ Software Engineer Machine Learning 募集期間 エントリーはこちら 東京</p>
              <a href="/corp/careers/graduates/event/rakuten-tech-camp-2028joiners/">詳細はこちら</a></section>
            </main>
            """,
        )
        digest = build_page_digest(page, Settings(digest_top_blocks=8, digest_top_links=10))
        jobs = await DecisionEngine(Settings()).extract_jobs_from_digest("Rakuten", page, digest)
        titles = {job.title for job in jobs}

        assert "夏の陣" in titles
        assert "Rakuten TECH Camp" in titles

    asyncio.run(run())
