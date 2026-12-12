"""SQLite access helpers.

A single small database holds the synthetic corpus, documents, benchmark
cases, and a local mirror of every trace that is sent to Sentry.  The mirror
exists so the UI can render a waterfall without a Sentry account; Sentry
remains the system of record for observability.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .config import settings
from .types import Document, Section

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id              TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL,
    title           TEXT NOT NULL,
    agency          TEXT NOT NULL,
    doc_type        TEXT NOT NULL,
    jurisdiction    TEXT NOT NULL,
    effective_date  TEXT NOT NULL,
    revision        TEXT NOT NULL,
    source_url      TEXT NOT NULL,
    authority       TEXT NOT NULL,
    lifecycle       TEXT NOT NULL,
    superseded_by   TEXT,
    is_synthetic    INTEGER NOT NULL DEFAULT 1,
    summary         TEXT NOT NULL,
    body            TEXT NOT NULL,
    checksum        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS document_sections (
    id              TEXT PRIMARY KEY,
    doc_id          TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal         INTEGER NOT NULL,
    heading         TEXT NOT NULL,
    text            TEXT NOT NULL,
    requirement_key TEXT
);

CREATE TABLE IF NOT EXISTS benchmark_cases (
    id              TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL,
    query           TEXT NOT NULL,
    kind            TEXT NOT NULL,
    must_refuse     INTEGER NOT NULL DEFAULT 0,
    expected_keys_json TEXT,
    notes           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    id              TEXT PRIMARY KEY,
    created_at      TEXT NOT NULL,
    task_id         TEXT NOT NULL,
    mode            TEXT NOT NULL,
    query           TEXT NOT NULL,
    trace_id        TEXT NOT NULL,
    group_id        TEXT,
    duration_ms     INTEGER NOT NULL,
    provider        TEXT NOT NULL,
    model           TEXT NOT NULL,
    answer_json     TEXT NOT NULL,
    metrics_json    TEXT NOT NULL,
    sentry_event_id TEXT
);

CREATE TABLE IF NOT EXISTS spans (
    run_id          TEXT NOT NULL,
    span_id         TEXT NOT NULL,
    parent_span_id  TEXT,
    op              TEXT NOT NULL,
    name            TEXT NOT NULL,
    start_ms        REAL NOT NULL,
    end_ms          REAL NOT NULL,
    status          TEXT,
    attributes_json TEXT NOT NULL,
    PRIMARY KEY (run_id, span_id)
);

CREATE INDEX IF NOT EXISTS idx_sections_doc ON document_sections(doc_id);
CREATE INDEX IF NOT EXISTS idx_sections_key ON document_sections(requirement_key);
CREATE INDEX IF NOT EXISTS idx_runs_created ON runs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_trace ON runs(trace_id);
CREATE INDEX IF NOT EXISTS idx_spans_run ON spans(run_id);
"""


def db_path() -> Path:
    return Path(settings.db_path)


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    target = Path(path or db_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(path: str | Path | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        # Lightweight forward migration for databases created by earlier builds.
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(benchmark_cases)").fetchall()
        }
        if "expected_keys_json" not in columns:
            conn.execute("ALTER TABLE benchmark_cases ADD COLUMN expected_keys_json TEXT")
        conn.commit()


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def row_to_document(row: sqlite3.Row) -> Document:
    return Document(
        id=row["id"],
        task_id=row["task_id"],
        title=row["title"],
        agency=row["agency"],
        doc_type=row["doc_type"],
        jurisdiction=row["jurisdiction"],
        effective_date=row["effective_date"],
        revision=row["revision"],
        source_url=row["source_url"],
        authority=row["authority"],
        lifecycle=row["lifecycle"],
        superseded_by=row["superseded_by"],
        is_synthetic=bool(row["is_synthetic"]),
        summary=row["summary"],
        body=row["body"],
        checksum=row["checksum"],
    )


def row_to_section(row: sqlite3.Row) -> Section:
    return Section(
        id=row["id"],
        doc_id=row["doc_id"],
        ordinal=row["ordinal"],
        heading=row["heading"],
        text=row["text"],
        requirement_key=row["requirement_key"],
    )


def load_documents(conn: sqlite3.Connection, task_id: str | None = None) -> list[Document]:
    if task_id:
        rows = conn.execute(
            "SELECT * FROM documents WHERE task_id = ? ORDER BY effective_date DESC", (task_id,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM documents ORDER BY task_id, effective_date DESC"
        ).fetchall()
    return [row_to_document(r) for r in rows]


def load_sections(
    conn: sqlite3.Connection, task_id: str | None = None, doc_ids: list[str] | None = None
) -> list[Section]:
    if doc_ids is not None:
        if not doc_ids:
            return []
        placeholders = ",".join("?" for _ in doc_ids)
        rows = conn.execute(
            f"SELECT * FROM document_sections WHERE doc_id IN ({placeholders}) ORDER BY doc_id, ordinal",
            tuple(doc_ids),
        ).fetchall()
    elif task_id:
        rows = conn.execute(
            """SELECT s.* FROM document_sections s
               JOIN documents d ON d.id = s.doc_id
               WHERE d.task_id = ? ORDER BY s.doc_id, s.ordinal""",
            (task_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM document_sections ORDER BY doc_id, ordinal"
        ).fetchall()
    return [row_to_section(r) for r in rows]


def get_document(conn: sqlite3.Connection, doc_id: str) -> Document | None:
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return row_to_document(row) if row else None


def get_section(conn: sqlite3.Connection, section_id: str) -> Section | None:
    row = conn.execute(
        "SELECT * FROM document_sections WHERE id = ?", (section_id,)
    ).fetchone()
    return row_to_section(row) if row else None


def find_document_by_title(conn: sqlite3.Connection, title: str) -> Document | None:
    if not title:
        return None
    needle = title.strip().lower()
    rows = conn.execute("SELECT * FROM documents").fetchall()
    exact = [r for r in rows if r["title"].strip().lower() == needle]
    if exact:
        return row_to_document(exact[0])
    contains = [
        r
        for r in rows
        if needle and (needle in r["title"].lower() or r["title"].lower() in needle)
    ]
    if contains:
        return row_to_document(contains[0])
    # Last resort: share a distinctive token with the title.
    tokens = {t for t in needle.replace("-", " ").split() if len(t) > 5}
    scored = []
    for r in rows:
        title_tokens = set(r["title"].lower().replace("-", " ").split())
        overlap = len(tokens & title_tokens)
        if overlap:
            scored.append((overlap, r))
    if scored:
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return row_to_document(scored[0][1])
    return None


def corpus_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    docs = conn.execute(
        """SELECT task_id, COUNT(*) AS docs,
                  SUM(CASE WHEN lifecycle = 'current' THEN 1 ELSE 0 END) AS current_docs
           FROM documents GROUP BY task_id ORDER BY task_id"""
    ).fetchall()
    sections = conn.execute("SELECT COUNT(*) AS n FROM document_sections").fetchone()["n"]
    cases = conn.execute("SELECT COUNT(*) AS n FROM benchmark_cases").fetchone()["n"]
    return {
        "documents": sum(int(r["docs"]) for r in docs),
        "current_documents": sum(int(r["current_docs"]) for r in docs),
        "sections": int(sections),
        "benchmark_cases": int(cases),
        "by_task": {r["task_id"]: int(r["docs"]) for r in docs},
    }


def save_run(
    conn: sqlite3.Connection,
    run: dict[str, Any],
    spans: list[dict[str, Any]],
    *,
    event_id: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO runs
           (id, created_at, task_id, mode, query, trace_id, group_id, duration_ms,
            provider, model, answer_json, metrics_json, sentry_event_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            run["id"],
            run["created_at"],
            run["task_id"],
            run["mode"],
            run["query"],
            run["trace_id"],
            run.get("group_id"),
            run["duration_ms"],
            run["provider"],
            run["model"],
            json.dumps(run["answer"], ensure_ascii=False),
            json.dumps(run["metrics"], ensure_ascii=False),
            event_id,
        ),
    )
    for span in spans:
        conn.execute(
            """INSERT INTO spans
               (run_id, span_id, parent_span_id, op, name, start_ms, end_ms, status, attributes_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run["id"],
                span["span_id"],
                span.get("parent_span_id"),
                span["op"],
                span["name"],
                span["start_ms"],
                span["end_ms"],
                span.get("status"),
                json.dumps(span.get("attributes", {}), ensure_ascii=False),
            ),
        )
    conn.commit()


def get_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    if not row:
        return None
    return hydrate_run(conn, row)


def hydrate_run(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    spans = [
        {
            "span_id": s["span_id"],
            "parent_span_id": s["parent_span_id"],
            "op": s["op"],
            "name": s["name"],
            "start_ms": s["start_ms"],
            "end_ms": s["end_ms"],
            "status": s["status"],
            "attributes": json.loads(s["attributes_json"] or "{}"),
        }
        for s in conn.execute(
            "SELECT * FROM spans WHERE run_id = ? ORDER BY start_ms, end_ms DESC", (row["id"],)
        ).fetchall()
    ]
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "task_id": row["task_id"],
        "mode": row["mode"],
        "query": row["query"],
        "trace_id": row["trace_id"],
        "group_id": row["group_id"],
        "duration_ms": row["duration_ms"],
        "provider": row["provider"],
        "model": row["model"],
        "answer": json.loads(row["answer_json"]),
        "metrics": json.loads(row["metrics_json"]),
        "sentry_event_id": row["sentry_event_id"],
        "spans": spans,
        "sentry_url": settings.trace_url(row["trace_id"]),
    }


def list_runs(conn: sqlite3.Connection, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        """SELECT id, created_at, task_id, mode, query, trace_id, duration_ms, provider, model,
                  json_extract(answer_json, '$.summary') AS summary
           FROM runs ORDER BY created_at DESC LIMIT ?""",
        (max(1, min(limit, 100)),),
    ).fetchall()
    return [dict(r) for r in rows]


def latest_benchmark(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM runs WHERE mode = 'benchmark' ORDER BY created_at DESC LIMIT 1"
    ).fetchone()
    return hydrate_run(conn, row) if row else None
