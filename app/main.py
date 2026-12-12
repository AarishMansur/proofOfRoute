"""FastAPI application: JSON API plus the bundled single-page interface."""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import AGENT_VERSION, __version__, db, telemetry
from .agent import DISCLAIMER, execute_compare, execute_single
from .benchmark import run_benchmark
from .config import settings
from .retrieval import current_requirement_keys, retrieve
from .seed import TASKS, TASK_BY_ID

log = logging.getLogger("proofroute.api")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
BENCHMARK_LOCK = threading.Lock()

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"(?<![\d])(\+?\d[\d\s().-]{7,}\d)(?![\d])")
SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
ID_VALUE_RE = re.compile(
    r"\b(?:passport|identity|id|document|licen[cs]e)\s*(?:number|no\.?|#)\s*"
    r"(?:is|was)?\s*[:#-]?\s*[A-Z0-9][A-Z0-9-]{4,}",
    re.IGNORECASE,
)
DOB_RE = re.compile(
    r"\b(?:date of birth|dob)\b\s*(?:is|was)?\s*[:#-]?\s*\d", re.IGNORECASE
)


class RunRequest(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    task_id: str = Field(min_length=2, max_length=80)
    mode: Literal["evidence_first", "baseline", "after", "before"] = "evidence_first"
    # Optional stable ids for Sentry Conversations grouping and user attribution.
    conversation_id: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    user_id: str | None = Field(default=None, min_length=1, max_length=128)


class CompareRequest(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    task_id: str = Field(min_length=2, max_length=80)
    conversation_id: str | None = Field(
        default=None, min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_-]+$"
    )
    user_id: str | None = Field(default=None, min_length=1, max_length=128)


def clean_query(raw: str) -> str:
    return re.sub(r"\s+", " ", raw or "").strip()


def find_pii(text: str) -> list[str]:
    """Detect obvious personal data before it can enter a prompt or a trace."""
    found: list[str] = []
    if EMAIL_RE.search(text):
        found.append("an email address")
    if SSN_RE.search(text):
        found.append("a social security number")
    for match in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", match.group(1))
        if 7 <= len(digits) <= 15:
            # Do not flag ISO dates such as 2026-02-01.
            if not re.fullmatch(r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}", match.group(1).strip()):
                found.append("a phone number")
                break
    if ID_VALUE_RE.search(text):
        found.append("an identity document number")
    if DOB_RE.search(text):
        found.append("a date of birth")
    return found


def require_task(task_id: str) -> dict[str, Any]:
    task = TASK_BY_ID.get(task_id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown task '{task_id}'. Choose one of: {', '.join(TASK_BY_ID)}.",
        )
    return task.to_dict()


def validated_query(raw: str) -> str:
    query = clean_query(raw)
    if len(query) < 3:
        raise HTTPException(status_code=422, detail="Enter a request with at least 3 characters.")
    if len(query) > 500:
        raise HTTPException(status_code=422, detail="Keep the request under 500 characters.")
    pii = find_pii(query)
    if pii:
        raise HTTPException(
            status_code=422,
            detail=(
                "ProofRoute does not collect personal information, so this request was blocked. "
                "Remove " + ", ".join(pii) + " and describe the task generically."
            ),
        )
    return query


def _task_cards(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    counts = {
        row["task_id"]: int(row["n"])
        for row in conn.execute(
            "SELECT task_id, COUNT(*) AS n FROM documents GROUP BY task_id"
        ).fetchall()
    }
    cards = []
    for task in TASKS:
        data = task.to_dict()
        data["document_count"] = counts.get(task.id, 0)
        data["requirement_count"] = len(current_requirement_keys(conn, task.id))
        cards.append(data)
    return cards


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    telemetry.SENTRY_STATUS.update(telemetry.init_sentry())
    log.info(
        "ProofRoute %s ready | provider=%s | sentry=%s",
        __version__,
        settings.effective_provider,
        "on" if telemetry.SENTRY_STATUS.get("enabled") else "local mirror only",
    )
    yield


app = FastAPI(
    title="ProofRoute",
    version=__version__,
    description=(
        "An evidence-first agent for synthetic government-service documents. "
        "This is a technical demonstration, not official advice."
    ),
    lifespan=lifespan,
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    telemetry.capture_exception(
        exc, tags={"http.route": request.url.path, "http.method": request.method}
    )
    return JSONResponse(
        status_code=500,
        content={
            "detail": "The agent run failed. Check the server logs; if Sentry is configured, the "
            "exception is attached to the trace."
        },
    )


# ----------------------------------------------------------------------
# Pages
# ----------------------------------------------------------------------
@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ----------------------------------------------------------------------
# Config and corpus
# ----------------------------------------------------------------------
@app.get("/healthz")
def healthz() -> dict[str, Any]:
    with db.session() as conn:
        stats = db.corpus_stats(conn)
    return {
        "status": "ok" if stats["documents"] else "empty",
        "documents": stats["documents"],
        "seed_required": stats["documents"] == 0,
        "version": __version__,
    }


@app.get("/api/config")
def api_config() -> dict[str, Any]:
    with db.session() as conn:
        stats = db.corpus_stats(conn)
    return {
        "version": __version__,
        "agent_version": AGENT_VERSION,
        "provider": {
            "requested": settings.llm_provider,
            "effective": settings.effective_provider,
            "model": (
                settings.openai_model
                if settings.effective_provider == "openai"
                else "proofroute-synthetic-v1"
            ),
            "base_url": (
                settings.openai_base_url if settings.effective_provider == "openai" else None
            ),
            "reason": settings.provider_reason,
        },
        "sentry": {
            "enabled": telemetry.SENTRY_STATUS.get("enabled", False),
            "available": telemetry.SENTRY_STATUS.get("available", False),
            "environment": telemetry.SENTRY_STATUS.get("environment"),
            "release": telemetry.SENTRY_STATUS.get("release"),
            "releases": [
                telemetry.release_for_mode("before"),
                telemetry.release_for_mode("after"),
            ],
            "sample_rate": telemetry.SENTRY_STATUS.get("sample_rate"),
            "reason": telemetry.SENTRY_STATUS.get("reason"),
        },
        "freshness_months": settings.freshness_months,
        "min_scope_confidence": settings.min_scope_confidence,
        "trace_content": settings.trace_content,
        "disclaimer": DISCLAIMER,
        "corpus": stats,
        "seeded": stats["documents"] > 0,
    }


@app.get("/api/tasks")
def api_tasks() -> dict[str, Any]:
    with db.session() as conn:
        return {"tasks": _task_cards(conn)}


@app.get("/api/tasks/{task_id}")
def api_task(task_id: str) -> dict[str, Any]:
    require_task(task_id)
    with db.session() as conn:
        for card in _task_cards(conn):
            if card["id"] == task_id:
                return card
    raise HTTPException(status_code=404, detail="Task not found.")


@app.get("/api/documents")
def api_documents(task_id: str | None = Query(default=None)) -> dict[str, Any]:
    if task_id:
        require_task(task_id)
    with db.session() as conn:
        docs = db.load_documents(conn, task_id)
        counts = {
            row["doc_id"]: int(row["n"])
            for row in conn.execute(
                "SELECT doc_id, COUNT(*) AS n FROM document_sections GROUP BY doc_id"
            ).fetchall()
        }
    return {
        "documents": [
            {
                **doc.to_dict(),
                "body": None,
                "section_count": counts.get(doc.id, 0),
            }
            for doc in docs
        ],
        "disclaimer": DISCLAIMER,
    }


@app.get("/api/documents/{doc_id}")
def api_document(doc_id: str) -> dict[str, Any]:
    with db.session() as conn:
        doc = db.get_document(conn, doc_id)
        if doc is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        sections = db.load_sections(conn, doc_ids=[doc_id])
    return {
        "document": doc.to_dict(),
        "sections": [section.to_dict() for section in sections],
        "disclaimer": DISCLAIMER,
    }


@app.get("/api/benchmark/cases")
def api_benchmark_cases() -> dict[str, Any]:
    with db.session() as conn:
        rows = conn.execute("SELECT * FROM benchmark_cases ORDER BY id").fetchall()
    return {
        "cases": [
            {
                "id": row["id"],
                "task_id": row["task_id"],
                "task_title": TASK_BY_ID[row["task_id"]].title,
                "query": row["query"],
                "kind": row["kind"],
                "must_refuse": bool(row["must_refuse"]),
                "notes": row["notes"],
            }
            for row in rows
        ]
    }


# ----------------------------------------------------------------------
# Agent runs
# ----------------------------------------------------------------------
@app.post("/api/runs")
def api_run(payload: RunRequest) -> dict[str, Any]:
    task = require_task(payload.task_id)
    query = validated_query(payload.query)
    with db.session() as conn:
        if not db.load_documents(conn, task["id"]):
            raise HTTPException(
                status_code=503,
                detail="The corpus is empty. Run `python seed_data.py` first.",
            )
        try:
            return execute_single(
                conn,
                query=query,
                task_id=task["id"],
                mode=payload.mode,
                conversation_id=payload.conversation_id,
                user_id=payload.user_id,
            )
        except Exception as exc:
            telemetry.capture_exception(
                exc, tags={"proofroute.mode": payload.mode, "proofroute.task_id": task["id"]}
            )
            raise


@app.post("/api/compare")
def api_compare(payload: CompareRequest) -> dict[str, Any]:
    task = require_task(payload.task_id)
    query = validated_query(payload.query)
    with db.session() as conn:
        if not db.load_documents(conn, task["id"]):
            raise HTTPException(
                status_code=503,
                detail="The corpus is empty. Run `python seed_data.py` first.",
            )
        try:
            return execute_compare(
                conn,
                query=query,
                task_id=task["id"],
                conversation_id=payload.conversation_id,
                user_id=payload.user_id,
            )
        except Exception as exc:
            telemetry.capture_exception(
                exc, tags={"proofroute.mode": "compare", "proofroute.task_id": task["id"]}
            )
            raise


@app.get("/api/runs")
def api_runs(limit: int = Query(default=20, ge=1, le=100)) -> dict[str, Any]:
    with db.session() as conn:
        return {"runs": db.list_runs(conn, limit=limit)}


@app.get("/api/runs/{run_id}")
def api_run_detail(run_id: str) -> dict[str, Any]:
    with db.session() as conn:
        run = db.get_run(conn, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found.")
    return run


@app.get("/api/traces/{trace_id}")
def api_trace(trace_id: str) -> dict[str, Any]:
    with db.session() as conn:
        rows = conn.execute(
            "SELECT * FROM runs WHERE trace_id = ? ORDER BY created_at", (trace_id,)
        ).fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="Trace not found in the local mirror.")
        runs = [db.hydrate_run(conn, row) for row in rows]
    return {
        "trace_id": trace_id,
        "sentry_url": settings.trace_url(trace_id),
        "runs": runs,
        "spans": [span for run in runs for span in run["spans"]],
    }


@app.post("/api/benchmark")
def api_benchmark() -> dict[str, Any]:
    if not BENCHMARK_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A benchmark run is already in progress.")
    try:
        with db.session() as conn:
            if not db.load_documents(conn):
                raise HTTPException(
                    status_code=503,
                    detail="The corpus is empty. Run `python seed_data.py` first.",
                )
            return run_benchmark(conn)
    except HTTPException:
        raise
    except Exception as exc:
        telemetry.capture_exception(exc, tags={"proofroute.mode": "benchmark"})
        raise
    finally:
        BENCHMARK_LOCK.release()


@app.get("/api/benchmark/latest")
def api_benchmark_latest() -> dict[str, Any]:
    with db.session() as conn:
        run = db.latest_benchmark(conn)
    if run is None:
        raise HTTPException(status_code=404, detail="No benchmark run yet.")
    return run


@app.get("/api/scope-check")
def api_scope_check(task_id: str, query: str = Query(min_length=3, max_length=500)) -> dict[str, Any]:
    """Explain, without running the model, whether the corpus covers a request."""
    require_task(task_id)
    cleaned = validated_query(query)
    with db.session() as conn:
        result = retrieve(conn, task_id, cleaned, top_k=8)
    return result.to_dict()


@app.get("/api/diagnostics")
def api_diagnostics() -> dict[str, Any]:
    """Small self-check used by the UI footer and by operators."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.session() as conn:
        stats = db.corpus_stats(conn)
        runs = conn.execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
        spans = conn.execute("SELECT COUNT(*) AS n FROM spans").fetchone()["n"]
    return {
        "time": now,
        "version": __version__,
        "agent_version": AGENT_VERSION,
        "provider": settings.effective_provider,
        "model": (
            settings.openai_model
            if settings.effective_provider == "openai"
            else "proofroute-synthetic-v1"
        ),
        "sentry": telemetry.SENTRY_STATUS,
        "corpus": stats,
        "runs": int(runs),
        "spans": int(spans),
        "freshness_months": settings.freshness_months,
        "disclaimer": DISCLAIMER,
    }
