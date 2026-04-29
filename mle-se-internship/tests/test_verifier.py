from app.core.models import FetchedPage, JobOpening
from app.core.verifier import EvidenceVerifier


def test_verifier_accepts_evidence_backed_open_japan_internship() -> None:
    page = FetchedPage(
        url="https://example.co.jp/recruit/internship/software",
        final_url="https://example.co.jp/recruit/internship/software",
        title="Software Engineer Internship",
        text="Tokyo Japan internship software engineer apply Python",
    )
    job = JobOpening(
        company="Example",
        title="Software Engineer Internship",
        location="Tokyo, Japan",
        category="SE",
        status="open",
        source_url=page.final_url,
        apply_url=page.final_url,
        evidence_text=page.text,
        confidence=0.8,
    )

    result = EvidenceVerifier().verify(job, page, "https://example.co.jp/recruit/")
    assert result.accepted


def test_verifier_rejects_closed_candidate_even_if_it_mentions_engineering() -> None:
    page = FetchedPage(
        url="https://example.co.jp/recruit/internship/software",
        final_url="https://example.co.jp/recruit/internship/software",
        title="Software Engineer Internship",
        text="Tokyo Japan internship software engineer 募集終了",
    )
    job = JobOpening(
        company="Example",
        title="Software Engineer Internship",
        location="Tokyo, Japan",
        category="SE",
        status="closed",
        source_url=page.final_url,
        apply_url=page.final_url,
        evidence_text=page.text,
        confidence=0.8,
    )

    result = EvidenceVerifier().verify(job, page, "https://example.co.jp/recruit/")
    assert not result.accepted
    assert "job status is closed" in result.reasons


def test_verifier_rejects_non_target_category() -> None:
    page = FetchedPage(
        url="https://example.co.jp/recruit/internship/business",
        final_url="https://example.co.jp/recruit/internship/business",
        title="Business Internship",
        text="Tokyo Japan internship business apply",
    )
    job = JobOpening(
        company="Example",
        title="Business Internship",
        location="Tokyo, Japan",
        category="Other",
        status="open",
        source_url=page.final_url,
        apply_url=page.final_url,
        evidence_text=page.text,
        confidence=0.8,
    )

    result = EvidenceVerifier().verify(job, page, "https://example.co.jp/recruit/")
    assert not result.accepted
    assert "category Other is not SE/MLE/Agent" in result.reasons


def test_verifier_rejects_recruiter_advice_page_even_when_it_mentions_internships() -> None:
    page = FetchedPage(
        url="https://working.example.co.jp/recruit/2028/contents/saiyo-tantousha-honne/",
        final_url="https://working.example.co.jp/recruit/2028/contents/saiyo-tantousha-honne/",
        title="採用担当者の本音",
        text="採用担当者の本音 就活に関するリアルなコメント インターンシップへ参加するとよいでしょう エンジニア メーカー キャリア",
    )
    job = JobOpening(
        company="Example",
        title="採用担当者の本音",
        location="Japan",
        category="SE",
        status="open",
        source_url=page.final_url,
        apply_url=page.final_url,
        summary="Detected target internship page.",
        evidence_text=page.text,
        confidence=0.55,
    )

    result = EvidenceVerifier().verify(job, page, "https://working.example.co.jp/recruit/")
    assert not result.accepted
    assert "content/advice/interview page is not a job opening" in result.reasons


def test_verifier_rejects_generic_recruiting_landing_page_as_job() -> None:
    page = FetchedPage(
        url="https://careers.example.com/new-graduates/",
        final_url="https://careers.example.com/new-graduates/",
        title="Students & New Graduates",
        text="Japan internships software engineer apply jobs and career information",
    )
    job = JobOpening(
        company="Example",
        title="Students & New Graduates",
        location="Japan",
        category="SE",
        status="open",
        source_url=page.final_url,
        apply_url=page.final_url,
        evidence_text=page.text,
        confidence=0.55,
    )

    result = EvidenceVerifier().verify(job, page, "https://careers.example.com/")
    assert not result.accepted
    assert "title is too generic or not a role/program title" in result.reasons
