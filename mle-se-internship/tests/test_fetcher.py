from app.core.fetcher import extract_links


def test_extract_links_normalizes_relative_urls() -> None:
    html = '<a href="/recruit/internship?utm_source=x"> Internship </a>'
    links = extract_links(html, "https://example.com/careers/")

    assert links[0].url == "https://example.com/recruit/internship"
    assert links[0].text == "Internship"
