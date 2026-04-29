from app.core.fetcher import extract_links


def test_extract_links_normalizes_relative_urls() -> None:
    html = '<a href="/recruit/internship?utm_source=x"> Internship </a>'
    links = extract_links(html, "https://example.com/careers/")

    assert links[0].url == "https://example.com/recruit/internship"
    assert links[0].text == "Internship"


def test_extract_links_reads_card_data_and_onclick_urls() -> None:
    html = """
    <div data-href="./contents/internship/it/">IT SOLUTION VIEW MORE</div>
    <button onclick="location.href='./contents/internship/dx/'">DX EXPERT VIEW MORE</button>
    <button onclick="window.open('./contents/internship/security/')">SECURITY VIEW MORE</button>
    """
    links = extract_links(html, "https://working.example.co.jp/recruit/2028/")

    urls = {link.url: link.text for link in links}
    assert urls["https://working.example.co.jp/recruit/2028/contents/internship/it/"] == "IT SOLUTION VIEW MORE"
    assert urls["https://working.example.co.jp/recruit/2028/contents/internship/dx/"] == "DX EXPERT VIEW MORE"
    assert urls["https://working.example.co.jp/recruit/2028/contents/internship/security/"] == "SECURITY VIEW MORE"
