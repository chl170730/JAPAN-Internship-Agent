from app.core.decision import DecisionEngine
from app.core.models import ExtractedLink, FetchedPage
from app.core.pipeline import _is_valid_extracted_job
from app.core.text_rules import classify_category, has_japan_context, has_strong_internship_context, is_target_job_text


def test_japanese_company_recruiting_page_counts_as_japan_context() -> None:
    text = "インターンシップ ITソリューション エンジニア 募集"
    assert has_japan_context(text, ["https://working.example.co.jp/recruit/2028/contents/internship/it/"])
    assert is_target_job_text(text, ["https://working.example.co.jp/recruit/2028/contents/internship/it/"])


def test_japanese_engineering_terms_classify_as_se() -> None:
    category, tags = classify_category("ITソリューション セキュリティ エンジニア インターンシップ")
    assert category == "SE"
    assert "SE" in tags


def test_fallback_extracts_japanese_internship_page() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/contents/internship/it/",
        final_url="https://working.example.co.jp/recruit/2028/contents/internship/it/",
        title="ITソリューションコース | インターンシップ",
        text="インターンシップ ITソリューション エンジニア 開発 募集 エントリー Python",
    )
    jobs = DecisionEngine()._extract_jobs_fallback("Example Japan", page)
    assert len(jobs) == 1
    assert jobs[0].category == "SE"
    assert jobs[0].location == "Japan"
    assert _is_valid_extracted_job(jobs[0], page.final_url, "https://working.example.co.jp/recruit/")


def test_employee_story_page_is_not_treated_as_internship_job() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/special/people_culture/people_culture_04.html",
        final_url="https://working.example.co.jp/recruit/special/people_culture/people_culture_04.html",
        title="インストラクター×新入社員（アプリケーションエンジニア）",
        text="インストラクター制度 新入社員 アプリケーションエンジニア 社員紹介 " + (" " * 10) + "ナビゲーション インターンシップ",
    )

    assert not has_strong_internship_context(page.title, page.final_url, page.text)
    assert DecisionEngine()._extract_jobs_fallback("Example Japan", page) == []


def test_new_graduate_recruiting_link_enters_frontier() -> None:
    link = ExtractedLink(
        url="https://working.example.co.jp/recruit/2028/",
        text="2028年卒向け採用サイトをオープンしました。",
    )
    selected = DecisionEngine()._select_links_fallback([link])
    assert selected
    assert selected[0].score >= 0.35


def test_internship_index_page_continues_to_detail_links() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/",
        final_url="https://working.example.co.jp/recruit/2028/",
        title="2028年新卒採用サイト",
        text="インターンシップ情報 IT SOLUTION ITソリューションコース エンジニア 開発 募集 VIEW MORE",
        links=[ExtractedLink(url="https://working.example.co.jp/recruit/2028/contents/internship/it/", text="IT SOLUTION VIEW MORE")],
    )
    classification = DecisionEngine()._classify_page_fallback(page)
    assert classification.page_type == "internship_program"
    assert classification.recommended_action == "select_next_links"


def test_login_navigation_does_not_hide_public_internship_detail() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/contents/internship/dx/",
        final_url="https://working.example.co.jp/recruit/2028/contents/internship/dx/",
        title="DXエキスパートコース｜インターンシップ",
        text="ログイン My Page DXエキスパートコース インターンシップ エンジニアリング データサイエンス 応募受付期間 2026.4.1",
    )
    classification = DecisionEngine()._classify_page_fallback(page)
    assert classification.page_type == "job_detail"
    assert classification.recommended_action == "extract_jobs"


def test_internship_course_url_is_detail_even_when_text_mentions_course() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/contents/internship/it/",
        final_url="https://working.example.co.jp/recruit/2028/contents/internship/it/",
        title="ITソリューションコース｜インターンシップ",
        text="ITソリューションコース インターンシップ エンジニア 開発 応募受付期間 VIEW MORE",
        links=[ExtractedLink(url="https://working.example.co.jp/recruit/2028/", text="Back")],
    )
    classification = DecisionEngine()._classify_page_fallback(page)
    assert classification.page_type == "job_detail"


def test_mixed_open_and_closed_internship_list_is_not_no_openings() -> None:
    page = FetchedPage(
        url="https://corp.example.co.jp/careers/graduates/event/",
        final_url="https://corp.example.co.jp/careers/graduates/event/",
        title="INTERNSHIP | 新卒採用",
        text="エンジニア職 募集中 Rakuten TECH Camp 長期インターンシップ ビジネス職 募集終了 Summer Internship",
        links=[
            ExtractedLink(
                url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                text="エンジニア職 募集中 Rakuten TECH Camp 2028年入社向け 長期インターンシップ",
            )
        ],
    )
    classification = DecisionEngine()._classify_page_fallback(page)
    assert classification.page_type != "no_openings"
    assert classification.should_continue


def test_graduate_event_detail_url_extracts_job_even_with_view_more_words() -> None:
    page = FetchedPage(
        url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
        final_url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
        title="Rakuten TECH Camp 2026（長期インターンシップ）",
        text="エンジニア職 募集中 Rakuten TECH Camp 2028年入社向け 長期インターンシップ エンジニア Python Java 応募 VIEW MORE",
        links=[ExtractedLink(url="https://example.com/apply", text="応募")],
    )
    classification = DecisionEngine()._classify_page_fallback(page)
    assert classification.page_type == "job_detail"
    assert DecisionEngine()._extract_jobs_fallback("Rakuten", page)


def test_graduate_event_links_are_prioritized_over_story_links() -> None:
    selected = DecisionEngine()._select_links_fallback(
        [
            ExtractedLink(
                url="https://corp.example.co.jp/careers/graduates/event/rakuten-tech-camp-2028joiners/",
                text="エンジニア職 募集中 Rakuten TECH Camp 2028年入社向け 長期インターンシップ",
            ),
            ExtractedLink(
                url="https://corp.example.co.jp/careers/topics/engineer1/",
                text="社員インタビュー エンジニア",
            ),
        ]
    )
    assert selected[0].url.endswith("/rakuten-tech-camp-2028joiners/")


def test_pure_consulting_course_is_not_se_internship() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/contents/internship/consulting/",
        final_url="https://working.example.co.jp/recruit/2028/contents/internship/consulting/",
        title="経営戦略コンサルティングコース｜インターンシップ",
        text="経営戦略コンサルティングコース インターンシップ 経営課題 応募受付期間",
    )
    assert DecisionEngine()._extract_jobs_fallback("Example Japan", page) == []


def test_business_only_internship_is_not_se_from_generic_development_words() -> None:
    page = FetchedPage(
        url="https://corp.example.co.jp/careers/graduates/internship/2026-winter/",
        final_url="https://corp.example.co.jp/careers/graduates/internship/2026-winter/",
        title="Rakuten Winter Internship 2026",
        text="ホーム 採用情報 新卒採用 Rakuten Winter Internship 2026 ビジネス職 募集中 新規事業開発 商品開発 応募 ENTRY",
    )
    assert DecisionEngine()._extract_jobs_fallback("Rakuten", page) == []
