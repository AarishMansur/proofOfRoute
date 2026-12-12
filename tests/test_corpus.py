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


