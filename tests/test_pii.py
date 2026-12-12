"""The PII guard runs before any text reaches a prompt, trace, or log."""

from __future__ import annotations

from app.main import clean_query, find_pii


def test_email_is_blocked():
    found = find_pii("Email me at alex.doe@example.com about the renewal.")
    assert "an email address" in found


def test_phone_number_is_blocked():
    found = find_pii("Call me on +1 (555) 123-4567 to confirm the appointment.")
    assert "a phone number" in found


def test_social_security_number_is_blocked():
    found = find_pii("My number is 123-45-6789, use that for the form.")
    assert "a social security number" in found


def test_identity_document_number_is_blocked():
    assert "an identity document number" in find_pii("My passport number is AB1234567.")
    assert "an identity document number" in find_pii(
        "Identity document number: AB-123456 was issued last year."
    )


def test_date_of_birth_is_blocked():
    assert "a date of birth" in find_pii("Date of birth: 1990-01-01.")
    assert "a date of birth" in find_pii("My DOB is 1 January 1990.")


def test_ordinary_requests_are_not_flagged():
    assert find_pii("Create a checklist for renewing my passport.") == []
    assert find_pii("How much does it cost to register a business?") == []
    assert find_pii("Is there a fee to correct a clerical error?") == []


def test_iso_dates_are_not_mistaken_for_phone_numbers():
    assert find_pii("The deadline is 2026-02-01 and the fee is 95 credits.") == []


def test_clean_query_collapses_whitespace():
    assert clean_query("  Create   a\nchecklist  ") == "Create a checklist"
