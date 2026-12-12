"""The published benchmark numbers are produced by the live pipeline."""

from __future__ import annotations


def test_benchmark_separates_the_two_agents(benchmark_run):
    answer = benchmark_run["answer"]
    modes = answer["modes"]
    baseline = modes["baseline"]
    evidence = modes["evidence_first"]

    assert modes["evidence_first"]["cases"] == 10
    assert evidence["passed"] == 10
    assert evidence["pass_rate"] == 1.0
    assert evidence["refusal_accuracy"] == 1.0
    assert evidence["presented_unsupported"] == 0
    assert evidence["coverage_mean"] >= 0.9
    assert evidence["grounding_rate"] > baseline["grounding_rate"]

    assert baseline["passed"] == 5
    assert baseline["pass_rate"] == 0.5
    assert baseline["refusal_accuracy"] == 1.0
    assert baseline["presented_unsupported"] == 51
    assert baseline["coverage_mean"] == 0.0
    assert baseline["grounding_rate"] == 0.0

    assert answer["comparison"]["presented_unsupported_reduction"] == 51
    assert answer["comparison"]["pass_rate_delta"] == 0.5
    assert answer["comparison"]["coverage_delta"] == 1.0
    assert answer["comparison"]["provenance_preserved_delta"] == 46


def test_both_agents_retrieve_and_extract_the_same_candidates(benchmark_run):
    modes = benchmark_run["answer"]["modes"]

    assert modes["baseline"]["retrieved_sections"] == 148
    assert modes["evidence_first"]["retrieved_sections"] == 148
    assert modes["baseline"]["extracted_claims"] == 51
    assert modes["evidence_first"]["extracted_claims"] == 51
    assert modes["baseline"]["provenance_preserved"] == 0
    assert modes["baseline"]["provenance_lost"] == 46
    assert modes["evidence_first"]["provenance_preserved"] == 46
    assert modes["evidence_first"]["provenance_lost"] == 0


def test_every_benchmark_case_is_graded(benchmark_run):
    rows = benchmark_run["answer"]["case_results"]
    assert len(rows) == 10
    assert {row["kind"] for row in rows} == {"in_scope", "refusal"}

    for row in rows:
        assert row["modes"]["evidence_first"]["passed"] is True, row["case_id"]
        baseline = row["modes"]["baseline"]
        if row["kind"] == "refusal":
            assert baseline["passed"] is True, row["case_id"]
        else:
            assert baseline["passed"] is False, row["case_id"]
            assert baseline["presented_unsupported"] > 0, row["case_id"]
            assert baseline["provenance_preserved"] == 0, row["case_id"]
            assert row["modes"]["evidence_first"]["provenance_preserved"] > 0, row[
                "case_id"
            ]


def test_benchmark_trace_has_case_spans_and_sentry_metadata(benchmark_run):
    spans = benchmark_run["spans"]
    case_spans = [span for span in spans if span["op"] == "proofroute.benchmark.case"]

    assert len(case_spans) == 10
    assert len(spans) > 200
    assert {span["attributes"]["proofroute.benchmark.case_id"] for span in case_spans}
    assert benchmark_run["metrics"]["case_count"] == 10
    assert benchmark_run["metrics"]["trace"]["span_count"] == len(spans)
    assert benchmark_run["sentry_url"] is None
