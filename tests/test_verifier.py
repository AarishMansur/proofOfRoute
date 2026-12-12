"""Verifier taxonomy: every evidence failure maps to one visible status."""

from __future__ import annotations

from datetime import date

from app import db
from app.types import Claim
from app.verifier import audit_claim, extract_numbers, freshness_cutoff

AS_OF = date(2026, 12, 11)


def _claim(
    conn,
    section_id: str,
    *,
    requirement: str | None = None,
    quote: str | None = None,
    doc_id: str | None = None,
    source_title: str | None = None,
) -> Claim:
    section = db.get_section(conn, section_id)
    assert section is not None
    document = db.get_document(conn, section.doc_id)
    assert document is not None
    return Claim(
        id="C1",
        requirement=requirement or section.heading,
        reason="Test claim.",
        asserted_confidence=0.9,
        doc_id=doc_id or document.id,
        section_id=section_id,
        quote=section.text if quote is None else quote,
        source_title=source_title or document.title,
        requirement_key=section.requirement_key,
    )


def test_current_primary_passage_is_verified(conn):
    verdict = audit_claim(conn, _claim(conn, "PPT-R3-FORM"), as_of=AS_OF)

    assert verdict.status == "VERIFIED"
    assert all(check.passed for check in verdict.checks)
    assert verdict.evidence["quote_found"] is True
    assert verdict.evidence["normalized_match"] is True
    assert verdict.evidence_confidence >= 0.9
    assert verdict.source["doc_id"] == "DOC-PPT-011-R3"


def test_superseded_source_is_stale(conn):
    verdict = audit_claim(conn, _claim(conn, "PPT-R1-CASH"), as_of=AS_OF)

    assert verdict.status == "STALE"
    source_current = next(c for c in verdict.checks if c.name == "source_current")
    assert source_current.passed is False
    assert "superseded" in source_current.detail.lower()
    assert verdict.evidence["quote_found"] is True


def test_quote_not_in_source_is_unsupported(conn):
    verdict = audit_claim(
        conn,
        _claim(
            conn,
            "PPT-R3-FEE",
            quote="Every renewal application must include a handwritten travel story.",
        ),
        as_of=AS_OF,
    )

    assert verdict.status == "UNSUPPORTED"
    quote_check = next(c for c in verdict.checks if c.name == "quote_verbatim")
    assert quote_check.passed is False
    assert verdict.evidence["quote_found"] is False


def test_section_from_another_document_is_unsupported(conn):
    section = db.get_section(conn, "ID-R2-FORM")
    assert section is not None
    claim = _claim(conn, "ID-R2-FORM", doc_id="DOC-PPT-011-R3")

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    section_check = next(c for c in verdict.checks if c.name == "section_matches")
    assert section_check.passed is False
    assert "belongs to" in section_check.detail


def test_unofficial_source_needs_review(conn):
    verdict = audit_claim(conn, _claim(conn, "PPT-FAQ-WHITE"), as_of=AS_OF)

    assert verdict.status == "NEEDS_REVIEW"
    authority = next(c for c in verdict.checks if c.name == "source_authoritative")
    assert authority.passed is False
    assert verdict.evidence_confidence < 0.9


def test_secondary_optional_guidance_needs_review(conn):
    verdict = audit_claim(
        conn,
        _claim(
            conn,
            "REG-NOTE-INSURANCE",
            requirement="Obtain public liability insurance before opening.",
        ),
        as_of=AS_OF,
    )

    assert verdict.status == "NEEDS_REVIEW"
    mandatory = next(c for c in verdict.checks if c.name == "quote_is_mandatory")
    assert mandatory.passed is False
    assert "optional" in mandatory.detail.lower() or "recommended" in mandatory.detail.lower()


def test_claim_adding_a_number_needs_review(conn):
    verdict = audit_claim(
        conn,
        _claim(
            conn,
            "PPT-R3-FEE",
            requirement="Pay the 20-credit renewal fee.",
        ),
        as_of=AS_OF,
    )

    assert verdict.status == "NEEDS_REVIEW"
    details = next(c for c in verdict.checks if c.name == "claim_adds_no_details")
    assert details.passed is False
    assert "20" in details.detail


def test_short_quote_needs_review(conn):
    verdict = audit_claim(
        conn,
        _claim(conn, "REG-R4-NAME", quote="Reserve"),
        as_of=AS_OF,
    )

    assert verdict.status == "NEEDS_REVIEW"
    specific = next(c for c in verdict.checks if c.name == "quote_specific")
    assert specific.passed is False


def test_missing_document_is_unsupported(conn):
    claim = Claim(
        id="C9",
        requirement="Provide a signed lease agreement.",
        reason="A model remembered this.",
        asserted_confidence=0.88,
        doc_id="DOC-DOES-NOT-EXIST",
        section_id="NOPE-1",
        quote="A signed lease agreement must accompany every application.",
        source_title="Premises Checklist",
    )

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    assert verdict.source["resolved"] is False
    assert verdict.checks[0].name == "source_resolves"
    assert verdict.checks[0].passed is False


def test_no_citation_is_unsupported(conn):
    claim = Claim(
        id="C10",
        requirement="Bring a printed copy of your confirmation.",
        reason="Most offices ask for it.",
        asserted_confidence=0.86,
        source_title=None,
    )

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    assert "does not cite any source" in verdict.checks[0].detail


def test_freshness_cutoff_is_eighteen_months():
    assert (AS_OF - freshness_cutoff(AS_OF)).days >= 547
    assert (AS_OF - freshness_cutoff(AS_OF)).days <= 549


def test_number_extraction_ignores_thousands_separators():
    assert extract_numbers("Pay 1,250 credits by 2026.") == {"1250", "2026"}
