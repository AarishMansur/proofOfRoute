"""End-to-end agent behaviour with the deterministic synthetic provider."""

from __future__ import annotations

import json
from datetime import date

from app import telemetry
from app.agent import DISCLAIMER, PIPELINE_STAGES, run_agent
from app.config import settings

AS_OF = date(2026, 12, 11)
PASSPORT_QUERY = "Create a checklist for renewing my passport."
OUT_OF_SCOPE_QUERY = (
    "Can I get a same-day passport at the Atlasia embassy in another country?"
)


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
    assert answer["provenance"]["pipeline"]["stages"] == PIPELINE_STAGES


def test_summary_uses_correct_plural_forms(conn):
    result, _ = _run(conn)
    summary = result["answer"]["summary"]

    assert "1 unsupported claim was refused" in summary
    assert "1 source is stale" in summary
    assert "1 needs human review" in summary
    assert "claim(s)" not in summary
    assert "source(s)" not in summary


def test_both_agents_share_retrieval_and_extraction(conn):
    baseline, _ = _run(conn, mode="baseline")
    evidence, _ = _run(conn, mode="evidence_first")
    b_pipeline = baseline["answer"]["provenance"]["pipeline"]
    e_pipeline = evidence["answer"]["provenance"]["pipeline"]

    assert (
        baseline["answer"]["provenance"]["retrieval"]["section_count"]
        == evidence["answer"]["provenance"]["retrieval"]["section_count"]
        == 17
    )
    assert b_pipeline["extraction"] == e_pipeline["extraction"]
    assert b_pipeline["extraction"]["claims"] == 11
    assert b_pipeline["extraction"]["with_full_provenance"] == 10
    assert b_pipeline["planner"]["requirement_keys"] == e_pipeline["planner"][
        "requirement_keys"
    ]


def test_baseline_handoff_drops_provenance(conn):
    result, _ = _run(conn, mode="baseline")
    answer = result["answer"]
    counts = answer["counts"]
    handoff = answer["provenance"]["pipeline"]["handoff"]

    assert counts == {
        "total": 11,
        "VERIFIED": 0,
        "UNSUPPORTED": 11,
        "STALE": 0,
        "NEEDS_REVIEW": 0,
    }
    assert answer["refused"] is False
    assert answer["refused_items"] == []
    assert len(answer["checklist"]) == 11
    assert all(item["status"] == "UNSUPPORTED" for item in answer["checklist"])
    assert all(item["claim"]["quote"] is None for item in answer["checklist"])
    source_backed = [
        item for item in answer["checklist"] if item["claim"]["origin"] == "retrieval"
    ]
    assert len(source_backed) == 10
    assert all(item["claim"]["source_title"] for item in source_backed)
    assert all(item["claim"]["doc_id"] for item in source_backed)
    assert all(item["provenance_note"] for item in answer["checklist"])
    assert handoff["mode"] == "lossy_display_packet"
    assert handoff["fields_dropped"] == [
        "doc_id",
        "section_id",
        "quote",
        "requirement_key",
    ]
    assert handoff["provenance_preserved"] == 0
    assert handoff["provenance_lost"] == 10
    assert handoff["doc_ids_recovered_by_title"] == 10
    assert handoff["quotes_recovered"] == 0
    assert "0 verified" in answer["summary"]
    assert "11 unsupported" in answer["summary"]


def test_evidence_first_handoff_preserves_provenance(conn):
    result, _ = _run(conn, mode="evidence_first")
    handoff = result["answer"]["provenance"]["pipeline"]["handoff"]

    assert handoff["mode"] == "provenance_preserved"
    assert handoff["fields_dropped"] == []
    assert handoff["provenance_preserved"] == 10
    assert handoff["provenance_lost"] == 0
    assert handoff["quotes_recovered"] == 0


def test_both_agents_refuse_the_same_out_of_scope_request(conn):
    for mode in ("baseline", "evidence_first"):
        result, _ = _run(conn, query=OUT_OF_SCOPE_QUERY, mode=mode)
        answer = result["answer"]

        assert answer["refused"] is True, mode
        assert answer["checklist"] == []
        assert answer["counts"]["total"] == 0
        assert answer["refusal"]["hard_terms"]
        assert "embassy" in answer["refusal"]["reason"].lower()
        assert result["metrics"]["refused"] is True
        assert result["metrics"]["retrieval_confidence"] is not None
        assert answer["provenance"]["retrieval"]["in_scope"] is False
        assert answer["provenance"]["pipeline"]["stages"] == [
            "planner",
            "source_retrieval",
            "scope_guard",
            "refusal",
        ]


def test_each_run_gets_its_own_trace_id(conn):
    _, first = _run(conn)
    _, second = _run(conn)

    assert first.trace_id != second.trace_id
    assert len(first.trace_id) == 32
    assert len(second.trace_id) == 32


def test_each_session_gets_a_conversation_and_user_identity(conn):
    _, first = _run(conn)
    _, second = _run(conn)

    assert first.conversation_id.startswith("conv_")
    assert first.conversation_id != second.conversation_id
    assert first.user_id == settings.demo_user_id


def test_session_accepts_an_explicit_conversation_and_user():
    session = telemetry.new_session(
        kind="test",
        query=PASSPORT_QUERY,
        task_id="passport_renewal",
        mode="evidence_first",
        conversation_id="conv_explicit_123",
        user_id="user_explicit_123",
    )

    assert session.conversation_id == "conv_explicit_123"
    assert session.user_id == "user_explicit_123"


def test_every_gen_ai_span_carries_the_conversation_id(conn):
    _, session = _run(conn)
    ai_spans = [
        span for span in telemetry.public_spans(session) if span["op"].startswith("gen_ai.")
    ]

    assert ai_spans
    assert all(
        span["attributes"]["gen_ai.conversation.id"] == session.conversation_id
        for span in ai_spans
    )


def test_trace_contains_agent_tool_and_verification_spans(conn):
    _, session = _run(conn)
    spans = telemetry.public_spans(session)
    names = [span["name"] for span in spans]
    ops = [span["op"] for span in spans]

    roots = [span for span in spans if span["parent_span_id"] is None]
    assert len(roots) == 1
    assert roots[0]["op"] == "gen_ai.invoke_agent"
    assert "gen_ai.chat" in ops
    assert any(name.startswith("execute_tool search_synthetic_corpus") for name in names)
    assert any(name.startswith("execute_tool check_request_scope") for name in names)
    assert any(name.startswith("execute_tool handoff_provenance") for name in names)
    assert any(name.startswith("execute_tool audit_claims") for name in names)
    assert any(name.startswith("execute_tool finalize_answer") for name in names)
    assert names.count("execute_tool verify_claim_evidence") == 11

    chat_purposes = {
        span["attributes"].get("proofroute.llm.purpose")
        for span in spans
        if span["op"] == "gen_ai.chat"
    }
    assert chat_purposes == {"planner", "extraction"}

    claim_spans = [
        span
        for span in spans
        if span["op"] == "gen_ai.execute_tool"
        and "proofroute.claim.id" in span["attributes"]
    ]
    assert len(claim_spans) == 11
    assert {span["attributes"]["proofroute.claim.status"] for span in claim_spans} == {
        "VERIFIED",
        "STALE",
        "NEEDS_REVIEW",
        "UNSUPPORTED",
    }
    assert all(span["end_ms"] >= span["start_ms"] for span in spans)

    handoff = next(span for span in spans if "handoff_provenance" in span["name"])
    assert handoff["status"] is None
    assert handoff["attributes"]["proofroute.handoff.provenance_preserved"] == 10
    assert json.loads(handoff["attributes"]["proofroute.handoff.fields_dropped"]) == []

    root = roots[0]
    assert root["attributes"]["proofroute.mode"] == "evidence_first"
    assert root["attributes"]["proofroute.pipeline.shared"] is True
    assert root["attributes"]["proofroute.claims.verified"] == 8
    assert root["attributes"]["gen_ai.usage.total_tokens"] > 0


def test_baseline_trace_marks_the_handoff_as_the_failure(conn):
    _, session = _run(conn, mode="baseline")
    spans = telemetry.public_spans(session)
    handoff = next(span for span in spans if "handoff_provenance" in span["name"])
    roots = [span for span in spans if span["parent_span_id"] is None]

    assert handoff["status"] == "error"
    assert handoff["attributes"]["proofroute.handoff.mode"] == "lossy_display_packet"
    assert handoff["attributes"]["proofroute.handoff.provenance_preserved"] == 0
    assert set(
        json.loads(handoff["attributes"]["proofroute.handoff.fields_dropped"])
    ) == {"doc_id", "section_id", "quote", "requirement_key"}
    assert (
        handoff["attributes"]["proofroute.handoff.doc_ids_recovered_by_title"] == 10
    )
    assert roots[0]["attributes"]["proofroute.handoff.provenance_preserved"] == 0
    assert roots[0]["attributes"]["proofroute.claims.verified"] == 0
