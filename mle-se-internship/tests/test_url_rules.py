from app.core.url_rules import is_same_site_or_allowed, normalize_url


def test_normalize_url_removes_tracking() -> None:
    assert normalize_url("https://example.com/jobs?utm_source=x&id=1") == "https://example.com/jobs?id=1"


def test_same_site_allows_co_jp_root_domain() -> None:
    assert is_same_site_or_allowed(
        "https://working.example.co.jp/recruit/2028/",
        "https://www.example.co.jp/career/",
    )


def test_allowed_external_ats() -> None:
    assert is_same_site_or_allowed("https://jobs.lever.co/company/role", "https://company.example/careers")
