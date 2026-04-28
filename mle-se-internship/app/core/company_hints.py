from __future__ import annotations

from dataclasses import dataclass

from app.core.models import SourceCandidate


@dataclass(frozen=True)
class CompanyHint:
    aliases: tuple[str, ...]
    canonical_company: str
    candidates: tuple[tuple[str, str, str], ...]


HINTS = [
    CompanyHint(
        aliases=("nri", "野村総合研究所", "nomura research institute"),
        canonical_company="野村総合研究所 (NRI)",
        candidates=(
            ("https://working.nri.co.jp/recruit/", "野村総合研究所（NRI）の新卒向け総合案内サイト", "Official NRI graduate recruiting site."),
            ("https://www.nri.com/jp/career.html", "採用情報 | 野村総合研究所", "Official NRI careers information."),
        ),
    ),
    CompanyHint(
        aliases=("rakuten", "楽天", "楽天グループ"),
        canonical_company="Rakuten",
        candidates=(("https://corp.rakuten.co.jp/careers/", "Rakuten Careers", "Official Rakuten careers site."),),
    ),
    CompanyHint(
        aliases=("sony", "sony japan", "ソニー"),
        canonical_company="Sony Group",
        candidates=(
            ("https://www.sony.com/ja/SonyInfo/Jobs/", "Sony Group 採用情報", "Official Sony Group jobs site."),
            ("https://www.sony-semicon.com/ja/careers/", "Sony Semiconductor Careers", "Official Sony Semiconductor careers site."),
        ),
    ),
    CompanyHint(
        aliases=("woven", "woven by toyota", "toyota"),
        canonical_company="Woven by Toyota",
        candidates=(("https://www.woven.toyota/en/careers/", "Woven by Toyota Careers", "Official Woven by Toyota careers site."),),
    ),
    CompanyHint(
        aliases=("mercari", "メルカリ"),
        canonical_company="Mercari",
        candidates=(("https://careers.mercari.com/", "Mercari Careers", "Official Mercari careers site."),),
    ),
    CompanyHint(
        aliases=("line yahoo", "line", "yahoo japan", "ly corporation"),
        canonical_company="LY Corporation / LINE Yahoo",
        candidates=(("https://www.lycorp.co.jp/ja/recruit/", "LY Corporation Recruit", "Official LY Corporation recruiting site."),),
    ),
    CompanyHint(
        aliases=("preferred networks", "pfn"),
        canonical_company="Preferred Networks",
        candidates=(("https://www.preferred.jp/en/careers/", "Preferred Networks Careers", "Official Preferred Networks careers site."),),
    ),
    CompanyHint(
        aliases=("paypay",),
        canonical_company="PayPay",
        candidates=(("https://www.paypay-corp.co.jp/career/", "PayPay Career", "Official PayPay career site."),),
    ),
    CompanyHint(
        aliases=("dena", "ディー・エヌ・エー"),
        canonical_company="DeNA",
        candidates=(("https://dena.com/jp/recruit/", "DeNA Recruit", "Official DeNA recruiting site."),),
    ),
    CompanyHint(
        aliases=("cyberagent", "cyber agent", "サイバーエージェント"),
        canonical_company="CyberAgent",
        candidates=(("https://www.cyberagent.co.jp/careers/", "CyberAgent Careers", "Official CyberAgent careers site."),),
    ),
    CompanyHint(
        aliases=("smartnews", "smart news"),
        canonical_company="SmartNews",
        candidates=(("https://www.smartnews.com/careers/", "SmartNews Careers", "Official SmartNews careers site."),),
    ),
    CompanyHint(
        aliases=("google", "google japan"),
        canonical_company="Google Japan",
        candidates=(("https://www.google.com/about/careers/applications/locations/tokyo/", "Google Careers Tokyo", "Official Google careers location page."),),
    ),
    CompanyHint(
        aliases=("microsoft", "microsoft japan"),
        canonical_company="Microsoft Japan",
        candidates=(("https://jobs.careers.microsoft.com/global/en/search?q=Japan", "Microsoft Careers Japan", "Official Microsoft careers search."),),
    ),
    CompanyHint(
        aliases=("amazon", "amazon japan"),
        canonical_company="Amazon Japan",
        candidates=(("https://www.amazon.jobs/en/locations/japan", "Amazon Jobs Japan", "Official Amazon jobs location page."),),
    ),
    CompanyHint(
        aliases=("apple", "apple japan"),
        canonical_company="Apple Japan",
        candidates=(("https://jobs.apple.com/en-us/search?location=japan-JPNC", "Apple Jobs Japan", "Official Apple jobs search for Japan."),),
    ),
]


def company_hint_candidates(company_query: str) -> tuple[str | None, list[SourceCandidate]]:
    needle = company_query.strip().lower()
    for hint in HINTS:
        if needle in {alias.lower() for alias in hint.aliases}:
            return (
                hint.canonical_company,
                [
                    SourceCandidate(
                        url=url,
                        title=title,
                        snippet=reason,
                        source_type="official_recruiting_page",
                        confidence=0.86,
                        reason=f"Seeded official source hint: {reason}",
                    )
                    for url, title, reason in hint.candidates
                ],
            )
    return None, []
