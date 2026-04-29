from app.core.decision import _deterministic_queries, _japanese_recruiting_queries, _target_graduation_years


def test_graduation_year_queries_follow_japanese_recruiting_cycle() -> None:
    assert _target_graduation_years(2026) == [2028, 2027, 2029]


def test_deterministic_queries_are_japanese_recruiting_queries() -> None:
    queries = _deterministic_queries("Rakuten")
    joined = "\n".join(queries).lower()

    assert "careers internship" not in joined
    assert "software engineer careers" not in joined
    assert "2028卒" in joined
    assert "2027卒" in joined
    assert all(
        any(term in query for term in ["採用", "新卒", "インターン", "エンジニア", "技術職", "2028卒", "2027卒"])
        for query in queries
    )


def test_llm_generated_english_only_queries_are_filtered_out() -> None:
    queries = _japanese_recruiting_queries(
        [
            "Rakuten Japan internship software engineer careers",
            "Rakuten 2028卒 インターンシップ エンジニア",
            "Rakuten machine learning internship Japan",
            "Rakuten 新卒採用 技術職 インターン",
        ]
    )

    assert queries == [
        "Rakuten 2028卒 インターンシップ エンジニア",
        "Rakuten 新卒採用 技術職 インターン",
    ]
