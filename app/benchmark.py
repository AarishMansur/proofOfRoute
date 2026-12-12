"""Benchmark harness.

Runs every case through both agents inside ONE Sentry trace.  The benchmark is
not a separate scoring script that reads pre-baked output: it calls the same
``run_agent`` and the same verifier as the web app, so the numbers in the UI are
the numbers in the trace.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from . import telemetry
from .agent import _policy, execute_single, run_agent
from .config import settings
from .db import save_run
from .retrieval import current_requirement_keys
from .seed import TASK_BY_ID

MODES = ("baseline", "evidence_first")
PASS_COVERAGE = 0.9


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
    }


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
                    }
                )

        modes = {
            "baseline": _aggregate(case_results, "baseline"),
            "evidence_first": _aggregate(case_results, "evidence_first"),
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
