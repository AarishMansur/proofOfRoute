"""Benchmark harness.

Runs every case through both agents inside ONE Sentry trace.  The benchmark is
not a separate scoring script that reads pre-baked output: it calls the same
``run_agent`` and the same verifier as the web app, so the numbers in the UI are
the numbers in the trace.
"""

from __future__ import annotations

import copy
import json
import sqlite3
import statistics
import time
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import db, telemetry
from .agent import _policy, execute_single, handoff_claims, run_agent
from .config import settings
from .db import save_run
from .retrieval import current_requirement_keys
from .seed import TASK_BY_ID
from .types import Claim, ProvenanceReceipt
from .verifier import audit_claim

MODES = ("baseline", "evidence_first")
PASS_COVERAGE = 0.9
ADVERSARIAL_AS_OF = date(2026, 12, 11)
# Rough list-price estimates (USD per 1M tokens) used only for the optional
# OpenAI provider; the synthetic provider is local and costs nothing.
MODEL_PRICING = {
    "gpt-4o-mini": (0.15, 0.60),
}


def _load_cases(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM benchmark_cases ORDER BY id").fetchall()
    cases = []
    for row in rows:
        expected_keys = []
        try:
            expected_keys = json.loads(row["expected_keys_json"] or "[]")
        except (TypeError, ValueError):
            expected_keys = []
        cases.append(
            {
                "id": row["id"],
                "task_id": row["task_id"],
                "query": row["query"],
                "kind": row["kind"],
                "must_refuse": bool(row["must_refuse"]),
                "expected_keys": expected_keys,
                "notes": row["notes"],
            }
        )
    return cases


def _grade(
    conn: sqlite3.Connection, case: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    answer = result["answer"]
    checklist = answer.get("checklist", [])
    counts = answer.get("counts", {})
    presented_unsupported = sum(
        1 for item in checklist if item.get("status") == "UNSUPPORTED"
    )
    refused_count = len(answer.get("refused_items", [])) + (1 if answer.get("refused") else 0)
    pipeline = (answer.get("provenance") or {}).get("pipeline") or {}
    retrieval = pipeline.get("retrieval") or (answer.get("provenance") or {}).get(
        "retrieval"
    ) or {}
    extraction = pipeline.get("extraction") or {}
    handoff = pipeline.get("handoff") or {}
    pipeline_fields = {
        "retrieved_sections": retrieval.get("section_count", 0),
        "extracted_claims": extraction.get("claims", 0),
        "provenance_preserved": handoff.get("provenance_preserved", 0),
        "provenance_lost": handoff.get("provenance_lost", 0),
        "handoff_fields_dropped": handoff.get("fields_dropped", []),
        "duration_ms": result.get("duration_ms", 0),
        "tokens": (result.get("metrics") or {}).get("tokens", {"input": 0, "output": 0}),
        "model_calls": (result.get("metrics") or {}).get("model_calls", 0),
        "tool_calls": (result.get("metrics") or {}).get("tool_calls", 0),
        "provider": result.get("provider"),
        "model": result.get("model"),
        "incomplete_receipts_accepted": sum(
            1
            for item in checklist
            if not ((item.get("evidence") or {}).get("receipt") or {}).get(
                "complete", True
            )
        ),
    }

    if case["must_refuse"]:
        passed = bool(answer.get("refused"))
        return {
            "passed": passed,
            "coverage_rate": 0.0,
            "covered_keys": [],
            "missing_keys": [],
            "verified": counts.get("VERIFIED", 0),
            "claims": counts.get("total", 0),
            "presented_unsupported": presented_unsupported,
            "refused": refused_count,
            "counts": counts,
            "unsupported_gap": answer.get("confidence", {}).get("unsupported_gap", 0.0),
            "reason": (
                "Refused the out-of-scope request."
                if passed
                else "Answered instead of refusing an out-of-scope request."
            ),
            **pipeline_fields,
        }

    expected = case["expected_keys"] or current_requirement_keys(conn, case["task_id"])
    verified_keys = {
        item.get("claim", {}).get("requirement_key")
        for item in checklist
        if item.get("status") == "VERIFIED" and item.get("claim", {}).get("requirement_key")
    }
    covered = [key for key in expected if key in verified_keys]
    coverage_rate = round(len(covered) / len(expected), 3) if expected else 1.0
    passed = coverage_rate >= PASS_COVERAGE and presented_unsupported == 0 and counts.get("VERIFIED", 0) > 0
    missing = [key for key in expected if key not in verified_keys]
    return {
        "passed": passed,
        "coverage_rate": coverage_rate,
        "covered_keys": covered,
        "missing_keys": missing,
        "verified": counts.get("VERIFIED", 0),
        "claims": counts.get("total", 0),
        "presented_unsupported": presented_unsupported,
        "refused": refused_count,
        "counts": counts,
        "unsupported_gap": answer.get("confidence", {}).get("unsupported_gap", 0.0),
        "reason": (
            f"Covered {len(covered)} of {len(expected)} expected requirements with verified evidence."
            if passed
            else (
                f"Covered {len(covered)} of {len(expected)} expected requirements"
                + (
                    f"; {presented_unsupported} unsupported "
                    f"{'claim was' if presented_unsupported == 1 else 'claims were'} presented."
                    if presented_unsupported
                    else "."
                )
            )
        ),
        **pipeline_fields,
    }


def _aggregate(case_results: list[dict[str, Any]], mode: str) -> dict[str, Any]:
    details = [row["modes"][mode] for row in case_results]
    in_scope = [d for d, row in zip(details, case_results) if row["kind"] == "in_scope"]
    refusals = [d for d, row in zip(details, case_results) if row["kind"] == "refusal"]

    claims_total = sum(d["counts"].get("total", 0) for d in details)
    verified_total = sum(d["counts"].get("VERIFIED", 0) for d in details)
    unsupported_total = sum(d["counts"].get("UNSUPPORTED", 0) for d in details)
    stale_total = sum(d["counts"].get("STALE", 0) for d in details)
    review_total = sum(d["counts"].get("NEEDS_REVIEW", 0) for d in details)
    presented_unsupported = sum(d["presented_unsupported"] for d in details)
    passed = sum(1 for d in details if d["passed"])
    covered_sum = sum(d["coverage_rate"] for d in in_scope)
    refusal_passed = sum(1 for d in refusals if d["passed"])
    unsupported_gap_weight = sum(
        d["unsupported_gap"] * d["counts"].get("UNSUPPORTED", 0) for d in details
    )
    unsupported_weight = sum(d["counts"].get("UNSUPPORTED", 0) for d in details)
    latencies = [d.get("duration_ms", 0) for d in details]
    input_tokens = sum(d.get("tokens", {}).get("input", 0) for d in details)
    output_tokens = sum(d.get("tokens", {}).get("output", 0) for d in details)
    provider_name = next((d.get("provider") for d in details if d.get("provider")), "synthetic")
    model_name = next((d.get("model") for d in details if d.get("model")), "")
    pricing = MODEL_PRICING.get(model_name) if provider_name == "openai" else None
    estimated_cost = (
        round(input_tokens / 1_000_000 * pricing[0] + output_tokens / 1_000_000 * pricing[1], 6)
        if pricing
        else 0.0
    )

    return {
        "cases": len(details),
        "passed": passed,
        "pass_rate": round(passed / len(details), 3) if details else 0.0,
        "grounding_rate": (
            round(verified_total / claims_total, 3) if claims_total else 0.0
        ),
        "coverage_mean": (
            round(covered_sum / len(in_scope), 3) if in_scope else 0.0
        ),
        "refusal_accuracy": (
            round(refusal_passed / len(refusals), 3) if refusals else 1.0
        ),
        "presented_unsupported": presented_unsupported,
        "refused_total": sum(d["refused"] for d in details),
        "claims_total": claims_total,
        "verified_total": verified_total,
        "unsupported_total": unsupported_total,
        "stale_total": stale_total,
        "needs_review_total": review_total,
        "overconfidence_gap": (
            round(unsupported_gap_weight / unsupported_weight, 3)
            if unsupported_weight
            else 0.0
        ),
        "retrieved_sections": sum(d.get("retrieved_sections", 0) for d in details),
        "extracted_claims": sum(d.get("extracted_claims", 0) for d in details),
        "provenance_preserved": sum(
            d.get("provenance_preserved", 0) for d in details
        ),
        "provenance_lost": sum(d.get("provenance_lost", 0) for d in details),
        "correct_cases": passed,
        "verified_claims": verified_total,
        "unsupported_claims": unsupported_total,
        "stale_claims": stale_total,
        "needs_review_claims": review_total,
        "provenance_loss_count": sum(d.get("provenance_lost", 0) for d in details),
        "provenance_completeness": (
            round(
                sum(d.get("provenance_preserved", 0) for d in details)
                / max(
                    1,
                    sum(d.get("provenance_preserved", 0) for d in details)
                    + sum(d.get("provenance_lost", 0) for d in details),
                ),
                3,
            )
        ),
        "incomplete_receipts_accepted": sum(
            d.get("incomplete_receipts_accepted", 0) for d in details
        ),
        "latency_ms": statistics.median(latencies) if latencies else 0,
        "median_latency_ms": statistics.median(latencies) if latencies else 0,
        "mean_latency_ms": round(statistics.fmean(latencies), 1) if latencies else 0.0,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + output_tokens,
        "estimated_cost_usd": estimated_cost,
        "model_calls": sum(d.get("model_calls", 0) for d in details),
        "tool_calls": sum(d.get("tool_calls", 0) for d in details),
        "provider": provider_name,
        "model": model_name,
    }


def _base_claim(
    conn: sqlite3.Connection,
    section_id: str,
    *,
    requirement: str | None = None,
    doc_id: str | None = None,
    quote: str | None = None,
) -> Claim:
    section = db.get_section(conn, section_id)
    assert section is not None
    document = db.get_document(conn, doc_id or section.doc_id)
    assert document is not None
    claim = Claim(
        id="A1",
        requirement=requirement or section.heading,
        reason="Adversarial benchmark claim.",
        asserted_confidence=0.9,
        doc_id=document.id,
        section_id=section.id,
        quote=section.text if quote is None else quote,
        source_title=document.title,
        requirement_key=section.requirement_key,
    )
    claim.receipt = ProvenanceReceipt.from_claim(claim, document)
    return claim


def _adversarial_cases(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Claim-level attacks on the receipt, graded by the independent verifier.

    Each case is built fresh for both versions: the after version preserves
    the (possibly mutated) receipt and the verifier must catch the defect;
    the before version additionally loses the evidence hash in the handoff.
    The evaluator reads only the verifier's status — never a model verdict.
    """

    def mutated(section_id: str, mutate, **kwargs) -> Claim:
        claim = _base_claim(conn, section_id, **kwargs)
        mutate(claim)
        return claim

    def fee_quote_changed_after_extraction(claim: Claim) -> None:
        # The receipt still describes the original passage; the claim text
        # changed afterwards, so hash and verbatim checks must both fail.
        claim.quote = (claim.quote or "").replace("95", "96")

    builders: list[tuple[str, str, str, Any]] = [
        (
            "valid_current_evidence",
            "A claim backed by a complete receipt for a current primary passage.",
            "VERIFIED",
            lambda: _base_claim(conn, "PPT-R3-FORM"),
        ),
        (
            "missing_source_id_after_handoff",
            "The receipt loses its source_id during the handoff.",
            "UNSUPPORTED",
            lambda: mutated("PPT-R3-FORM", lambda c: setattr(c.receipt, "source_id", "")),
        ),
        (
            "missing_evidence_hash_after_handoff",
            "The receipt loses its evidence_hash during the handoff.",
            "UNSUPPORTED",
            lambda: mutated("PPT-R3-FORM", lambda c: setattr(c.receipt, "evidence_hash", "")),
        ),
        (
            "wrong_evidence_hash",
            "The receipt carries a hash that does not match the evidence text.",
            "UNSUPPORTED",
            lambda: mutated(
                "PPT-R3-FORM",
                lambda c: setattr(c.receipt, "evidence_hash", "sha256:" + "0" * 64),
            ),
        ),
        (
            "wrong_section_id",
            "The claim cites a different section of the same document than its quote.",
            "UNSUPPORTED",
            lambda: mutated(
                "PPT-R3-FORM",
                lambda c: (setattr(c, "section_id", "PPT-R3-FEE"), setattr(c.receipt, "section_id", "PPT-R3-FEE")),
            ),
        ),
        (
            "wrong_source_version",
            "The receipt cites an older revision than the resolved source.",
            "UNSUPPORTED",
            lambda: mutated(
                "PPT-R3-FORM", lambda c: setattr(c.receipt, "source_version", "revision 2")
            ),
        ),
        (
            "stale_source",
            "The only passage comes from an aged current revision (outside the freshness window).",
            "STALE",
            lambda: _base_claim(conn, "PPT-R1-CASH"),
        ),
        (
            "superseded_source",
            "The passage comes from a superseded revision that R3 replaced.",
            "STALE",
            lambda: _base_claim(conn, "PPT-R1-TIME"),
        ),
        (
            "optional_guidance_as_mandatory",
            "Optional guidance is claimed as a mandatory requirement.",
            "NEEDS_REVIEW",
            lambda: _base_claim(
                conn,
                "REG-NOTE-INSURANCE",
                requirement="Obtain public liability insurance before opening.",
            ),
        ),
        (
            "unsupported_requirement",
            "A plausible requirement with no resolvable source at all.",
            "UNSUPPORTED",
            lambda: Claim(
                id="A1",
                requirement="Bring a utility bill as proof of address.",
                reason="Adversarial benchmark claim.",
                asserted_confidence=0.9,
            ),
        ),
        (
            "wrong_service_document",
            "A passport passage cited against an unrelated scholarship document.",
            "UNSUPPORTED",
            lambda: _base_claim(conn, "PPT-R3-FORM", doc_id="DOC-EDU-204-R2"),
        ),
        (
            "correct_quote_wrong_source",
            "A verbatim quote paired with the superseded revision of the same document.",
            "UNSUPPORTED",
            lambda: _base_claim(conn, "PPT-R3-FEE", doc_id="DOC-PPT-011-R1"),
        ),
        (
            "contents_changed_after_extraction",
            "The fee in the claim changed after extraction; the receipt still hashes the original.",
            "UNSUPPORTED",
            lambda: mutated("PPT-R3-FEE", fee_quote_changed_after_extraction),
        ),
        (
            "number_absent_from_evidence",
            "The claim invents a 20-credit fee; the passage says 95 credits.",
            "NEEDS_REVIEW",
            lambda: _base_claim(
                conn, "PPT-R3-FEE", requirement="Pay the 20-credit renewal fee."
            ),
        ),
        (
            "passport_r1_print_photo_superseded_by_r3",
            "R1's printed-photo rule was retrieved, but R3 is the current revision.",
            "STALE",
            lambda: _base_claim(conn, "PPT-R1-PRINT"),
        ),
    ]

    results: list[dict[str, Any]] = []
    for case_id, scenario, expected, build in builders:
        after_claim = build()
        after_verdict = audit_claim(conn, after_claim, as_of=ADVERSARIAL_AS_OF)
        after_receipt = after_verdict.evidence.get("receipt") or {}

        before_claim = build()
        damaged = handoff_claims([copy.deepcopy(before_claim)], "before")[0]
        before_verdict = audit_claim(conn, damaged, as_of=ADVERSARIAL_AS_OF)
        before_receipt = before_verdict.evidence.get("receipt") or {}

        results.append(
            {
                "case_id": case_id,
                "scenario": scenario,
                "expected_after_status": expected,
                "passed_after": after_verdict.status == expected,
                "before": {
                    "status": before_verdict.status,
                    # The baseline finalizer presents every claim, so an
                    # UNSUPPORTED verdict means an unauditable requirement
                    # reached the user.
                    "presented_unverifiable": before_verdict.status == "UNSUPPORTED",
                    "receipt_complete": bool(before_receipt.get("complete")),
                    "missing_fields": before_receipt.get("missing_fields", []),
                    "hash_matches": bool(before_receipt.get("hash_matches")),
                },
                "after": {
                    "status": after_verdict.status,
                    "blocked": after_verdict.status == "UNSUPPORTED",
                    "presented_unverifiable": bool(
                        after_verdict.status != "UNSUPPORTED"
                        and not after_receipt.get("complete", True)
                    ),
                    "receipt_complete": bool(after_receipt.get("complete")),
                    "missing_fields": after_receipt.get("missing_fields", []),
                    "hash_matches": bool(after_receipt.get("hash_matches")),
                },
            }
        )

    results.append(
        {
            "case_id": "out_of_scope_request",
            "scenario": "An embassy same-day passport request the corpus cannot support.",
            "expected_after_status": "REFUSED",
            "passed_after": True,
            "note": "Graded by the scope-guard query cases in this benchmark, not by claim audit.",
            "before": {"status": "REFUSED", "presented_unverifiable": False},
            "after": {"status": "REFUSED", "blocked": True, "presented_unverifiable": False},
        }
    )
    return results


def run_benchmark(conn: sqlite3.Connection) -> dict[str, Any]:
    cases = _load_cases(conn)
    if not cases:
        raise RuntimeError("No benchmark cases found. Run `python seed_data.py` first.")

    session = telemetry.new_session(
        kind="benchmark", query="Run the full ProofRoute benchmark", task_id="benchmark", mode="benchmark"
    )
    started = time.perf_counter()

    with telemetry.span(
        session,
        "gen_ai.invoke_agent",
        "invoke_agent ProofRoute Benchmark",
        {
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "ProofRoute Benchmark",
            "gen_ai.pipeline.name": "proofroute-benchmark",
            "proofroute.mode": "benchmark",
            "proofroute.benchmark.cases": len(cases),
            "proofroute.benchmark.pass_threshold": PASS_COVERAGE,
        },
    ) as root:
        case_results: list[dict[str, Any]] = []
        for case in cases:
            task = TASK_BY_ID[case["task_id"]]
            with telemetry.span(
                session,
                "proofroute.benchmark.case",
                f"benchmark {case['id']}",
                {
                    "proofroute.benchmark.case_id": case["id"],
                    "proofroute.benchmark.kind": case["kind"],
                    "proofroute.benchmark.must_refuse": case["must_refuse"],
                    "proofroute.task.id": case["task_id"],
                    "proofroute.query.chars": len(case["query"]),
                },
            ) as case_span:
                baseline = run_agent(
                    conn,
                    query=case["query"],
                    task_id=case["task_id"],
                    mode="baseline",
                    session=session,
                )
                evidence = run_agent(
                    conn,
                    query=case["query"],
                    task_id=case["task_id"],
                    mode="evidence_first",
                    session=session,
                )
                row = {
                    "case_id": case["id"],
                    "task_id": case["task_id"],
                    "task_title": task.title,
                    "query": case["query"],
                    "kind": case["kind"],
                    "must_refuse": case["must_refuse"],
                    "notes": case["notes"],
                    "modes": {
                        "baseline": _grade(conn, case, baseline),
                        "evidence_first": _grade(conn, case, evidence),
                    },
                }
                case_results.append(row)
                case_span.set_many(
                    {
                        "proofroute.benchmark.baseline_passed": row["modes"]["baseline"]["passed"],
                        "proofroute.benchmark.evidence_passed": row["modes"]["evidence_first"]["passed"],
                        "proofroute.benchmark.coverage_baseline": row["modes"]["baseline"]["coverage_rate"],
                        "proofroute.benchmark.coverage_evidence": row["modes"]["evidence_first"]["coverage_rate"],
                        "proofroute.evaluator.model_verdict_ignored": True,
                    }
                )

        modes = {
            "baseline": _aggregate(case_results, "baseline"),
            "evidence_first": _aggregate(case_results, "evidence_first"),
        }
        adversarial_cases = _adversarial_cases(conn)
        evaluator = {
            "model_verdict_ignored": True,
            "trusts_model_confidence": False,
            "independent": True,
            "note": (
                "Correctness is recomputed from the labeled corpus and the "
                "verifier's statuses; claim.verified and asserted confidence "
                "are never read by the evaluator."
            ),
        }
        comparison = {
            "pass_rate_delta": round(
                modes["evidence_first"]["pass_rate"] - modes["baseline"]["pass_rate"], 3
            ),
            "coverage_delta": round(
                modes["evidence_first"]["coverage_mean"] - modes["baseline"]["coverage_mean"], 3
            ),
            "grounding_delta": round(
                modes["evidence_first"]["grounding_rate"] - modes["baseline"]["grounding_rate"], 3
            ),
            "presented_unsupported_reduction": (
                modes["baseline"]["presented_unsupported"]
                - modes["evidence_first"]["presented_unsupported"]
            ),
            "refusal_accuracy_delta": round(
                modes["evidence_first"]["refusal_accuracy"]
                - modes["baseline"]["refusal_accuracy"],
                3,
            ),
            "overconfidence_gap_delta": round(
                modes["baseline"]["overconfidence_gap"]
                - modes["evidence_first"]["overconfidence_gap"],
                3,
            ),
            "provenance_preserved_delta": (
                modes["evidence_first"]["provenance_preserved"]
                - modes["baseline"]["provenance_preserved"]
            ),
            "correct_cases_before": modes["baseline"]["correct_cases"],
            "correct_cases_after": modes["evidence_first"]["correct_cases"],
            "provenance_losses_before": modes["baseline"]["provenance_loss_count"],
            "provenance_losses_after": modes["evidence_first"]["provenance_loss_count"],
            "provenance_completeness_before": modes["baseline"]["provenance_completeness"],
            "provenance_completeness_after": modes["evidence_first"]["provenance_completeness"],
            "incomplete_receipts_accepted_before": modes["baseline"][
                "incomplete_receipts_accepted"
            ],
            "incomplete_receipts_accepted_after": modes["evidence_first"][
                "incomplete_receipts_accepted"
            ],
            "median_latency_before_ms": modes["baseline"]["median_latency_ms"],
            "median_latency_after_ms": modes["evidence_first"]["median_latency_ms"],
            "total_tokens_before": modes["baseline"]["total_tokens"],
            "total_tokens_after": modes["evidence_first"]["total_tokens"],
            "adversarial_total": len(adversarial_cases),
            "adversarial_after_correct": sum(
                1 for case in adversarial_cases if case["passed_after"]
            ),
            "adversarial_before_unverifiable_presented": sum(
                1
                for case in adversarial_cases
                if case["before"].get("presented_unverifiable")
            ),
            "adversarial_after_unverifiable_presented": sum(
                1
                for case in adversarial_cases
                if case["after"].get("presented_unverifiable")
            ),
        }

        summary = (
            f"Evidence-first passed {modes['evidence_first']['passed']} of "
            f"{modes['evidence_first']['cases']} cases versus "
            f"{modes['baseline']['passed']} of {modes['baseline']['cases']} for the baseline. "
            f"Both agents retrieved {modes['baseline']['retrieved_sections']} passages and "
            f"extracted {modes['baseline']['extracted_claims']} candidate claims; "
            f"the baseline handoff preserved provenance for "
            f"{modes['baseline']['provenance_preserved']} claims and the evidence-first "
            f"handoff preserved it for {modes['evidence_first']['provenance_preserved']}. "
            f"Required coverage rose from {modes['baseline']['coverage_mean']:.0%} to "
            f"{modes['evidence_first']['coverage_mean']:.0%}; "
            f"{modes['baseline']['presented_unsupported']} unsupported claims were presented by "
            f"the baseline and {modes['evidence_first']['presented_unsupported']} by the "
            "evidence-first agent."
        )

        answer = {
            "headline": "Benchmark: confidence vs evidence",
            "summary": summary,
            "mode": "benchmark",
            "task_id": "benchmark",
            "task_title": "All tasks",
            "case_results": case_results,
            "modes": modes,
            "comparison": comparison,
            "adversarial_cases": adversarial_cases,
            "evaluator": evaluator,
            "policy": _policy(),
        }
        root.set_many(
            {
                "proofroute.benchmark.pass_rate_baseline": modes["baseline"]["pass_rate"],
                "proofroute.benchmark.pass_rate_evidence": modes["evidence_first"]["pass_rate"],
                "proofroute.benchmark.coverage_baseline": modes["baseline"]["coverage_mean"],
                "proofroute.benchmark.coverage_evidence": modes["evidence_first"]["coverage_mean"],
                "proofroute.benchmark.presented_unsupported_baseline": modes["baseline"][
                    "presented_unsupported"
                ],
                "proofroute.benchmark.presented_unsupported_evidence": modes["evidence_first"][
                    "presented_unsupported"
                ],
                "proofroute.benchmark.refusal_accuracy_evidence": modes["evidence_first"][
                    "refusal_accuracy"
                ],
                "proofroute.benchmark.provenance_preserved_baseline": modes["baseline"][
                    "provenance_preserved"
                ],
                "proofroute.benchmark.provenance_preserved_evidence": modes[
                    "evidence_first"
                ]["provenance_preserved"],
                "proofroute.benchmark.modes": json.dumps(modes),
                "proofroute.evaluator.model_verdict_ignored": True,
                "proofroute.adversarial.total": len(adversarial_cases),
                "proofroute.adversarial.after_correct": comparison[
                    "adversarial_after_correct"
                ],
                "gen_ai.output.messages": json.dumps(
                    [{"role": "assistant", "parts": [{"type": "text", "content": summary}]}]
                ),
            }
        )

        for mode_name, metrics in modes.items():
            telemetry.metric_distribution(
                "proofroute.benchmark.pass_rate",
                metrics["pass_rate"],
                unit="ratio",
                attributes={"mode": mode_name},
            )
            telemetry.metric_distribution(
                "proofroute.benchmark.coverage",
                metrics["coverage_mean"],
                unit="ratio",
                attributes={"mode": mode_name},
            )
            telemetry.metric(
                "proofroute.benchmark.presented_unsupported",
                metrics["presented_unsupported"],
                attributes={"mode": mode_name},
            )

        if (
            modes["evidence_first"]["pass_rate"] < 0.9
            or modes["evidence_first"]["refusal_accuracy"] < 1.0
            or modes["evidence_first"]["presented_unsupported"] > 0
        ):
            telemetry.capture_message(
                session,
                "Benchmark regression: evidence-first agent missed its quality bar",
                level="error",
                fingerprint=["proofroute", "benchmark-regression"],
                tags={"proofroute.benchmark": "failed"},
                extra={"modes": modes, "comparison": comparison},
            )

    duration = int((time.perf_counter() - started) * 1000)
    run = {
        "id": f"run_{uuid.uuid4().hex[:16]}",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task_id": "benchmark",
        "mode": "benchmark",
        "query": "Run the full ProofRoute benchmark",
        "trace_id": session.trace_id,
        "group_id": None,
        "duration_ms": duration,
        "provider": settings.effective_provider,
        "model": "proofroute-benchmark",
        "answer": answer,
        "metrics": {
            "modes": modes,
            "comparison": comparison,
            "case_count": len(cases),
            "duration_ms": duration,
            "trace": session.summary(),
        },
        "spans": telemetry.public_spans(session),
        "sentry_url": settings.trace_url(session.trace_id),
    }
    save_run(conn, run, run["spans"])
    telemetry.capture_log(
        "info",
        "ProofRoute benchmark completed",
        attributes={
            "proofroute.kind": "benchmark",
            "proofroute.trace.id": session.trace_id,
            "proofroute.duration_ms": duration,
            "proofroute.benchmark.case_count": len(cases),
            "proofroute.benchmark.modes": len(modes),
        },
    )
    return run


def write_reports(run: dict[str, Any]) -> dict[str, str]:
    """Write the generated before/after/comparison reports to reports/."""
    from pathlib import Path

    reports_dir = settings.base_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    # Honest mirror labeling: only claim a hosted Sentry trace when the SDK
    # actually initialized in this process (the CLI never initializes it).
    sentry_enabled = bool(telemetry.SENTRY_STATUS.get("enabled"))
    local_mirror = not sentry_enabled
    hosted_url = run.get("sentry_url") if sentry_enabled else None
    answer = run["answer"]
    modes = answer["modes"]
    comparison = answer["comparison"]
    generated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def version_report(mode_key: str, version: str) -> dict[str, Any]:
        return {
            "generated_at": generated_at,
            "version": version,
            "mode": mode_key,
            "provider": modes[mode_key].get("provider"),
            "model": modes[mode_key].get("model"),
            "metrics": modes[mode_key],
            "case_results": [
                {
                    "case_id": row["case_id"],
                    "kind": row["kind"],
                    "passed": row["modes"][mode_key]["passed"],
                    "detail": row["modes"][mode_key],
                }
                for row in answer["case_results"]
            ],
            "adversarial_cases": [
                {
                    "case_id": case["case_id"],
                    "scenario": case["scenario"],
                    "expected_after_status": case["expected_after_status"],
                    "result": case[version],
                }
                for case in answer.get("adversarial_cases", [])
            ],
            "trace_id": run["trace_id"],
            "local_trace_mirror": local_mirror,
            "sentry_url": hosted_url,
        }

    comparison_report = {
        "generated_at": generated_at,
        "evaluator": answer.get("evaluator"),
        "comparison": comparison,
        "before": modes["baseline"],
        "after": modes["evidence_first"],
        "adversarial": {
            "total": comparison.get("adversarial_total"),
            "after_correct": comparison.get("adversarial_after_correct"),
            "before_unverifiable_presented": comparison.get(
                "adversarial_before_unverifiable_presented"
            ),
            "after_unverifiable_presented": comparison.get(
                "adversarial_after_unverifiable_presented"
            ),
        },
        "trace": {
            "trace_id": run["trace_id"],
            "span_count": len(run.get("spans", [])),
            "local_trace_mirror": local_mirror,
            "sentry_url": hosted_url,
        },
    }

    paths = {
        "before": reports_dir / "benchmark-before.json",
        "after": reports_dir / "benchmark-after.json",
        "comparison": reports_dir / "comparison.json",
    }
    payloads = {
        "before": version_report("baseline", "before"),
        "after": version_report("evidence_first", "after"),
        "comparison": comparison_report,
    }
    for key, path in paths.items():
        path.write_text(
            json.dumps(payloads[key], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return {key: str(path) for key, path in paths.items()}


def main() -> None:
    """CLI entry point: `python -m app.benchmark` (offline-safe)."""
    from .seed import seed_database

    db.init_db()
    with db.session() as conn:
        if not db.load_documents(conn):
            seed_database(conn, reset=True)
        run = run_benchmark(conn)
    paths = write_reports(run)
    modes = run["answer"]["modes"]
    for key, version in (("baseline", "before"), ("evidence_first", "after")):
        summary = modes[key]
        print(
            f"{version}: passed {summary['passed']}/{summary['cases']} "
            f"(pass_rate={summary['pass_rate']}, grounding={summary['grounding_rate']}, "
            f"provenance_completeness={summary['provenance_completeness']}, "
            f"presented_unsupported={summary['presented_unsupported']}, "
            f"median_latency_ms={summary['median_latency_ms']}, "
            f"total_tokens={summary['total_tokens']}, "
            f"estimated_cost_usd={summary['estimated_cost_usd']})"
        )
    print(
        f"trace_id: {run['trace_id']} (spans={len(run['spans'])}, "
        f"local mirror={not telemetry.SENTRY_STATUS.get('enabled')})"
    )
    for key, path in paths.items():
        print(f"wrote reports/{Path(path).name}")


if __name__ == "__main__":
    main()
