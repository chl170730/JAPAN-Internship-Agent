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
