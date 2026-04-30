from app.core.course_index import CourseIndexExtractor
from app.core.models import FetchedPage


def test_course_index_extracts_technical_courses_and_skips_consulting() -> None:
    page = FetchedPage(
        url="https://working.nri.co.jp/recruit/2028/",
        final_url="https://working.nri.co.jp/recruit/2028/",
        title="NRI RECRUIT 2028",
        text="""
        2028年卒向け採用サイト インターンシップ情報
        CONSULTING 経営戦略コンサルティングコース 現場のコンサルタントとチームで議論を重ねる
        応募受付期間 2026.4.1（水）～2026.5.27（水）正午締切
        IT SOLUTION ITソリューションコース 実際の現場で、ITを活用したサービス検討や課題解決に挑む
        応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 開催期間 東京 プログラミング
        DX EXPERT DXエキスパートコース エンジニアリング／データサイエンスを駆使して、新たなビジネスを創出する
        応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 東京 横浜 AI データサイエンス
        SECURITY セキュリティコース サイバーセキュリティの最前線で、自分の力で社会を守る
        応募受付期間 2026.4.1（水）～2026.6.2（火）正午締切 セキュリティ
        """,
    )

    result = CourseIndexExtractor().extract("野村総合研究所 (NRI)", page)

    assert result.used
    assert [job.title for job in result.jobs] == ["ITソリューションコース", "DXエキスパートコース", "セキュリティコース"]
    assert [job.source_url for job in result.jobs] == [
        "https://working.nri.co.jp/recruit/2028/contents/internship/it/",
        "https://working.nri.co.jp/recruit/2028/contents/internship/dx/",
        "https://working.nri.co.jp/recruit/2028/contents/internship/security/",
    ]
    assert result.rejected[0].title == "経営戦略コンサルティングコース"
    assert result.rejected[0].rejection_reasons == ["non-technical consulting course"]


def test_course_index_does_not_run_on_rakuten_engineer_parent_page() -> None:
    page = FetchedPage(
        url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
        final_url="https://corp.rakuten.co.jp/careers/graduates/recruit_engineer/",
        title="エンジニア職 | 新卒採用 | 楽天グループ株式会社",
        text="""
        2028年入社向け 夏のインターンシップ Rakuten TECH Camp 長期インターンシップ
        セキュリティ プライバシー 責任あるAI 採用情報 中途採用 新卒採用 イベント情報
        """,
    )

    result = CourseIndexExtractor().extract("Rakuten", page)

    assert not result.used
    assert result.jobs == []
    assert result.notes == ["course_index_fallback_skipped: page does not look like an internship course index"]
