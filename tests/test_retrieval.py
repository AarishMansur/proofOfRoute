"""Retrieval scope guard and requirement coverage keys."""

from __future__ import annotations

from app.retrieval import current_requirement_keys, retrieve

EXPECTED_KEYS = {
    "passport_renewal": {
        "ppr_form",
        "ppr_current_passport",
        "ppr_photo",
        "ppr_fee",
        "ppr_processing",
        "ppr_name_change",
        "ppr_minor",
        "ppr_lost",
    },
    "scholarship_application": {
        "sch_enrolment",
        "sch_transcript",
        "sch_statement",
        "sch_references",
        "sch_income",
        "sch_deadline",
        "sch_amount",
    },
    "business_registration": {
        "biz_name",
        "biz_office",
        "biz_director",
        "biz_articles",
        "biz_fee",
        "biz_beneficial",
        "biz_sector",
        "biz_processing",
    },
    "identity_correction": {
        "id_form",
        "id_evidence",
        "id_declaration",
        "id_fee",
        "id_time",
        "id_appointment",
    },
}


def test_every_task_has_the_expected_current_keys(conn):
    for task_id, expected in EXPECTED_KEYS.items():
        assert set(current_requirement_keys(conn, task_id)) == expected


def test_passport_checklist_request_is_in_scope(conn):
    result = retrieve(conn, "passport_renewal", "Create a checklist for renewing my passport.")

    assert result.in_scope is True
    assert result.sections
    assert result.confidence >= 0.28
    assert any(item.document.id == "DOC-PPT-011-R3" for item in result.sections)


def test_embassy_request_is_refused(conn):
    result = retrieve(
        conn,
        "passport_renewal",
        "Can I get a same-day passport at the Atlasia embassy in another country?",
    )

    assert result.in_scope is False
    assert "embassy" in result.reason.lower()
    assert "embassy" in result.hard_terms


def test_pet_request_is_refused(conn):
    result = retrieve(
        conn, "passport_renewal", "What documents do I need to bring my pet into Atlasia?"
    )

    assert result.in_scope is False
    assert result.reason


def test_unrelated_weather_request_is_refused(conn):
    result = retrieve(conn, "passport_renewal", "What is the weather in Atlasia today?")

    assert result.in_scope is False


def test_empty_request_is_refused(conn):
    result = retrieve(conn, "passport_renewal", "   ")

    assert result.in_scope is False
    assert "empty" in result.reason.lower()


def test_business_food_licence_question_is_in_scope(conn):
    result = retrieve(
        conn, "business_registration", "Do I need a licence to sell food from my shop?"
    )

    assert result.in_scope is True
    section_ids = {item.section.id for item in result.sections}
    assert "REG-R4-SECTOR" in section_ids


def test_scholarship_deadline_question_finds_current_rules(conn):
    result = retrieve(
        conn,
        "scholarship_application",
        "When is the student scholarship deadline and how much is the award?",
    )

    assert result.in_scope is True
    section_ids = {item.section.id for item in result.sections}
    assert section_ids & {"EDU-R2-DEADLINE", "EDU-R2-AMOUNT"}
    assert any(item.document.id == "DOC-EDU-204-R2" for item in result.sections)


def test_retrieval_result_serializes_without_document_bodies(conn):
    result = retrieve(conn, "identity_correction", "How do I correct my name?")
    payload = result.to_dict()

    assert payload["section_count"] == len(result.sections)
    assert "document" not in payload
    for section in payload["sections"]:
        assert "body" not in section
