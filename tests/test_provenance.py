"""Typed provenance receipts: completeness, hashes, handoff damage, privacy."""

from __future__ import annotations

import copy
from datetime import date

import pytest

from app import db, telemetry
from app.agent import handoff_claims, run_agent
from app.benchmark import _grade
from app.config import settings
from app.types import Claim, ProvenanceReceipt
from app.verifier import audit_claim

AS_OF = date(2026, 12, 11)
PASSPORT_QUERY = "Create a checklist for renewing my passport."


def _claim(conn, section_id: str) -> Claim:
    section = db.get_section(conn, section_id)
    assert section is not None
    document = db.get_document(conn, section.doc_id)
    assert document is not None
    claim = Claim(
        id="C1",
        requirement=section.heading,
        reason="Test claim.",
        asserted_confidence=0.9,
        doc_id=document.id,
        section_id=section.id,
        quote=section.text,
        source_title=document.title,
        requirement_key=section.requirement_key,
    )
    claim.receipt = ProvenanceReceipt.from_claim(claim, document)
    return claim


def test_complete_receipt_validates_and_hash_matches(conn):
    claim = _claim(conn, "PPT-R3-FORM")
    receipt = claim.receipt
    assert receipt is not None
    assert receipt.validate_complete() == []
    assert receipt.verify_hash() is True
    assert receipt.compute_hash() == receipt.evidence_hash
    assert receipt.compute_hash() == receipt.compute_hash()  # deterministic
    assert receipt.evidence_hash.startswith("sha256:")


@pytest.mark.parametrize(
    "field",
    [
        "claim_id",
        "source_id",
        "source_version",
        "section_id",
        "evidence_text",
        "evidence_hash",
        "effective_date",
    ],
)
def test_missing_receipt_field_is_unsupported(conn, field):
    claim = _claim(conn, "PPT-R3-FORM")
    setattr(claim.receipt, field, "")
    assert field in claim.receipt.validate_complete()

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    receipt_check = next(c for c in verdict.checks if c.name == "receipt_complete")
    assert receipt_check.passed is False
    assert verdict.evidence["receipt"]["complete"] is False


def test_wrong_evidence_hash_is_unsupported(conn):
    claim = _claim(conn, "PPT-R3-FORM")
    claim.receipt.evidence_hash = "sha256:" + "0" * 64

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    assert verdict.evidence["receipt"]["hash_matches"] is False


def test_wrong_source_version_is_unsupported(conn):
    claim = _claim(conn, "PPT-R3-FORM")
    claim.receipt.source_version = "revision 2"

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"
    receipt_check = next(c for c in verdict.checks if c.name == "receipt_complete")
    assert receipt_check.passed is False
    assert "revision" in receipt_check.detail


def test_superseded_receipt_is_stale_with_newer_source(conn):
    # PPT-R1-TIME shares its requirement key (ppr_processing) with the
    # current R3 revision, so the verifier can name the newer source.
    claim = _claim(conn, "PPT-R1-TIME")

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "STALE"
    assert verdict.evidence["receipt"]["complete"] is True
    assert verdict.evidence["receipt"]["source_version"] == "revision 1"
    assert verdict.newer_source is not None
    assert verdict.newer_source["doc_id"] == "DOC-PPT-011-R3"


def test_contents_changed_after_extraction_is_unsupported(conn):
    claim = _claim(conn, "PPT-R3-FEE")
    claim.quote = (claim.quote or "").replace("95", "96")

    verdict = audit_claim(conn, claim, as_of=AS_OF)

    assert verdict.status == "UNSUPPORTED"


def test_before_handoff_drops_evidence_hash_after_preserves_it(conn):
    claim = _claim(conn, "PPT-R3-FORM")
    original_hash = claim.receipt.evidence_hash

    before = handoff_claims([copy.deepcopy(claim)], "before")[0]
    after = handoff_claims([copy.deepcopy(claim)], "after")[0]

    assert before.receipt.evidence_hash == ""
    assert "evidence_hash" in before.receipt.validate_complete()
    assert after.receipt.evidence_hash == original_hash
    assert after.receipt.validate_complete() == []


def test_before_mode_presents_unverifiable_claim_after_blocks_it(client):
    before = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal", "mode": "before"},
    )
    after = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal", "mode": "after"},
    )

    assert before.status_code == 200
    assert after.status_code == 200
    before_answer = before.json()["answer"]
    after_answer = after.json()["answer"]
    assert before_answer["version"] == "before"
    assert after_answer["version"] == "after"
    assert before_answer["checklist"]
    assert all(item["status"] == "UNSUPPORTED" for item in before_answer["checklist"])
    assert all(item["status"] != "UNSUPPORTED" for item in after_answer["checklist"])
    assert after_answer["refused_items"]


def test_evaluator_ignores_model_verdict(conn):
    """A claim whose payload claims verified=true still fails grading."""
    case = {
        "id": "case-x",
        "task_id": "passport_renewal",
        "kind": "in_scope",
        "must_refuse": False,
        "expected_keys": ["passport_period"],
    }
    result = {
        "answer": {
            "checklist": [
                {
                    "status": "UNSUPPORTED",
                    "claim": {
                        "verified": True,
                        "requirement_key": "passport_period",
                        "asserted_confidence": 0.99,
                    },
                    "evidence": {"receipt": {"complete": False}},
                }
            ],
            "refused_items": [],
            "refused": False,
            "counts": {"total": 1, "VERIFIED": 0, "UNSUPPORTED": 1},
            "confidence": {"unsupported_gap": 0.9},
            "provenance": {"pipeline": {"extraction": {}, "handoff": {}, "retrieval": {}}},
        },
        "metrics": {"tokens": {"input": 1, "output": 1}},
        "provider": "synthetic",
        "model": "proofroute-synthetic-v1",
        "duration_ms": 1,
    }

    graded = _grade(conn, case, result)

    assert graded["passed"] is False
    assert graded["presented_unsupported"] == 1
    assert graded["incomplete_receipts_accepted"] == 1


def test_benchmark_adversarial_cases_all_blocked_after(benchmark_run):
    answer = benchmark_run["answer"]
    cases = answer["adversarial_cases"]

    assert len(cases) == 16
    assert answer["comparison"]["adversarial_after_correct"] == 16
    assert answer["comparison"]["adversarial_after_unverifiable_presented"] == 0
    assert answer["comparison"]["adversarial_before_unverifiable_presented"] > 0
    assert answer["evaluator"]["model_verdict_ignored"] is True
    assert answer["modes"]["evidence_first"]["provenance_completeness"] == 1.0
    assert answer["modes"]["baseline"]["incomplete_receipts_accepted"] > 0
    assert answer["modes"]["evidence_first"]["incomplete_receipts_accepted"] == 0


def test_local_trace_mode_without_dsn(conn):
    session = telemetry.new_session(
        kind="test", query=PASSPORT_QUERY, task_id="passport_renewal", mode="after"
    )
    result = run_agent(
        conn,
        query=PASSPORT_QUERY,
        task_id="passport_renewal",
        mode="after",
        session=session,
        as_of=AS_OF,
    )

    assert settings.trace_url(session.trace_id) is None
    assert result["answer"]["version"] == "after"
    spans = telemetry.public_spans(session)
    root = next(span for span in spans if span["parent_span_id"] is None)
    assert root["attributes"]["proofroute.version"] == "after"
    assert root["attributes"]["proofroute.release"] == "proofroute@after"
    assert root["attributes"]["proofroute.provenance_completeness"] == 1.0
    handoff = next(span for span in spans if "handoff_provenance" in span["name"])
    assert handoff["attributes"]["proofroute.provenance.receipts_validated"] is True
    assert handoff["attributes"]["proofroute.provenance.hash_after"] != "missing"


def test_synthetic_provider_makes_no_network_calls(conn, monkeypatch):
    import app.llm as llm_module

    def boom(*args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("synthetic provider attempted a network call")

    monkeypatch.setattr(llm_module.httpx, "post", boom)
    client = llm_module.LLMClient(force_synthetic=True)
    result = client.complete(
        purpose="planner",
        system="",
        user="",
        context={"conn": conn, "task_id": "passport_renewal", "query": PASSPORT_QUERY},
    )

    assert result.provider == "synthetic"


def test_no_dsn_in_browser_html_or_api(client):
    page = client.get("/").text
    config = client.get("/api/config").json()

    assert "dsn" not in config["sentry"]
    if settings.sentry_dsn:
        assert settings.sentry_dsn not in page
        assert settings.sentry_dsn not in str(config)


def test_personal_information_blocked_before_model_call(client):
    response = client.post(
        "/api/runs",
        json={
            "query": "Create a checklist, my email is alex@example.com and passport number is X1234567.",
            "task_id": "passport_renewal",
            "mode": "after",
        },
    )

    assert response.status_code == 422
    assert "blocked" in response.json()["detail"]
