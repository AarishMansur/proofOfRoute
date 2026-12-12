"""End-to-end agent behaviour with the deterministic synthetic provider."""

from __future__ import annotations

from datetime import date

from app import telemetry
from app.agent import DISCLAIMER, run_agent

AS_OF = date(2026, 12, 11)
PASSPORT_QUERY = "Create a checklist for renewing my passport."


def _run(conn, *, query=PASSPORT_QUERY, task_id="passport_renewal", mode="evidence_first"):
    session = telemetry.new_session(
        kind="test", query=query, task_id=task_id, mode=mode
    )
    result = run_agent(
        conn,
        query=query,
        task_id=task_id,
        mode=mode,
        session=session,
        as_of=AS_OF,
    )
    return result, session


def test_evidence_first_passport_checklist(conn):
    result, _ = _run(conn)
    answer = result["answer"]
    counts = answer["counts"]

    assert counts == {
        "total": 11,
        "VERIFIED": 8,
        "UNSUPPORTED": 1,
        "STALE": 1,
        "NEEDS_REVIEW": 1,
    }
    assert answer["refused"] is False
    assert len(answer["checklist"]) == 10
    assert len(answer["refused_items"]) == 1
    assert all(item["status"] != "UNSUPPORTED" for item in answer["checklist"])
    assert answer["refused_items"][0]["claim"]["origin"] == "prior_knowledge"
    assert "travel insurance" in answer["refused_items"][0]["requirement"].lower()
    assert answer["coverage"]["rate"] == 1.0
    assert answer["coverage"]["required_keys"] == 8
    assert len(answer["coverage"]["verified_keys"]) == 8
    assert answer["policy"]["disclaimer"] == DISCLAIMER
    assert result["metrics"]["grounding_rate"] == round(8 / 11, 3)


def test_summary_uses_correct_plural_forms(conn):
    result, _ = _run(conn)
    summary = result["answer"]["summary"]

    assert "1 unsupported claim was refused" in summary
    assert "1 source is stale" in summary
    assert "1 needs human review" in summary
    assert "claim(s)" not in summary
    assert "source(s)" not in summary


def test_baseline_presents_unsupported_claims(conn):
    result, _ = _run(conn, mode="baseline")
    answer = result["answer"]
    counts = answer["counts"]

    assert counts == {
        "total": 8,
        "VERIFIED": 1,
        "UNSUPPORTED": 3,
        "STALE": 3,
        "NEEDS_REVIEW": 1,
    }
    assert answer["refused"] is False
    assert answer["refused_items"] == []
    assert len(answer["checklist"]) == 8
    assert "1 needs review" in answer["summary"]
    assert sum(1 for item in answer["checklist"] if item["status"] == "UNSUPPORTED") == 3


def test_out_of_scope_request_is_refused_before_generation(conn):
    result, _ = _run(
        conn,
        query="Can I get a same-day passport at the Atlasia embassy in another country?",
    )
    answer = result["answer"]

    assert answer["refused"] is True
    assert answer["checklist"] == []
    assert answer["counts"]["total"] == 0
    assert answer["refusal"]["hard_terms"]
    assert "embassy" in answer["refusal"]["reason"].lower()
    assert result["metrics"]["refused"] is True
    assert result["metrics"]["retrieval_confidence"] is not None
    assert answer["provenance"]["retrieval"]["in_scope"] is False


