"""Corpus invariants: clearly synthetic, public-safe, and task-aligned."""

from __future__ import annotations

from app import db
from app.agent import DISCLAIMER, POLICY_RULES
from app.seed import BENCHMARK_CASES, DOCUMENTS, SYNTHETIC_PREFIX, TASKS


def test_corpus_is_explicitly_synthetic(conn):
    documents = db.load_documents(conn)

    assert len(documents) == 12
    assert len(TASKS) == 4
    assert len(BENCHMARK_CASES) == 10
    for document in documents:
        assert document.is_synthetic is True
        assert document.jurisdiction == "Atlasia (fictional)"
        assert document.source_url.startswith("https://demo.invalid/")
        assert document.body.startswith(SYNTHETIC_PREFIX)


def test_every_task_has_three_documents(conn):
    for task in TASKS:
        assert len(db.load_documents(conn, task.id)) == 3


def test_benchmark_has_both_in_scope_and_refusal_cases():
    kinds = [case["kind"] for case in BENCHMARK_CASES]
    assert kinds.count("in_scope") == 5
    assert kinds.count("refusal") == 5
    assert all(case["must_refuse"] for case in BENCHMARK_CASES if case["kind"] == "refusal")
    assert all(not case["must_refuse"] for case in BENCHMARK_CASES if case["kind"] == "in_scope")


def test_disclaimer_and_policy_are_explicit():
    assert DISCLAIMER == (
        "This is a technical demonstration using synthetic/public documents. "
        "It is not official advice."
    )
    assert len(POLICY_RULES) == 4
    assert all(rule.endswith(".") for rule in POLICY_RULES)
