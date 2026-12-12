"""Sentry Agent Tracing instrumentation.

Sentry is the system of record for what the agent did.  Every model call is a
``gen_ai.chat`` span, every tool call is a ``gen_ai.execute_tool`` span, and
the whole run is a ``gen_ai.invoke_agent`` span.  Verification failures are
recorded as span errors *and* as grouped Sentry issues (errors for the baseline
agent, warnings when the guardrail blocks a claim in the evidence-first agent).

A local mirror of each trace is also written to SQLite so the bundled UI can
render a waterfall without a Sentry account.  That mirror is explicitly labelled
as a mirror in the interface.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

try:  # pragma: no cover - exercised only when the dependency is missing
    import sentry_sdk

    SENTRY_AVAILABLE = True
except Exception:  # pragma: no cover
    sentry_sdk = None  # type: ignore[assignment]
    SENTRY_AVAILABLE = False

from . import AGENT_VERSION
from .config import settings

log = logging.getLogger("proofroute.telemetry")

MAX_ATTRIBUTE_CHARS = 6000


def _coerce(value: Any) -> Any:
    """Sentry span attributes accept primitives (complex values as JSON strings)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        return value[:MAX_ATTRIBUTE_CHARS]
    try:
        return json.dumps(value, ensure_ascii=False)[:MAX_ATTRIBUTE_CHARS]
    except (TypeError, ValueError):
        return str(value)[:MAX_ATTRIBUTE_CHARS]


def _clean_attributes(attributes: dict[str, Any] | None) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        coerced = _coerce(value)
        if coerced is not None:
            cleaned[key] = coerced
    return cleaned


def init_sentry() -> dict[str, Any]:
    """Initialise the SDK once. Returns a small status dict for the UI."""
    status = {
        "available": SENTRY_AVAILABLE,
        "enabled": False,
        "environment": settings.sentry_environment,
        "release": settings.sentry_release,
        "sample_rate": settings.sentry_traces_sample_rate,
        "reason": "",
    }
    if not SENTRY_AVAILABLE:
        status["reason"] = "sentry-sdk is not installed"
        return status
    if not settings.sentry_dsn:
        status["reason"] = "SENTRY_DSN is not set; traces are recorded to the local mirror only"
        return status

    major = 0
    try:
        major = int(str(sentry_sdk.VERSION).split(".")[0])
    except (TypeError, ValueError):
        pass

    kwargs: dict[str, Any] = {
        "dsn": settings.sentry_dsn,
        "environment": settings.sentry_environment,
        "release": settings.sentry_release,
        "traces_sample_rate": settings.sentry_traces_sample_rate,
        "debug": settings.sentry_debug,
    }
    # In SDK 3.x the old ``send_default_pii`` option is gone and every data
    # category is controlled by ``data_collection``.  Passing the removed
    # option makes ``init`` raise, so it must not be sent to 3.x clients.
    if major and major < 3:
        kwargs["send_default_pii"] = settings.sentry_send_pii
    # Explicitly opt in to gen_ai inputs/outputs (prompts, responses, tool
    # calls).  The default is already on in SDK 3.x, but making it explicit
    # matches the Agent Monitoring setup and keeps the privacy toggle honest.
    if major == 0 or major >= 2:
        data_collection: dict[str, Any] = {
            "gen_ai": {
                "inputs": bool(settings.trace_content),
                "outputs": bool(settings.trace_content),
            },
            # ``set_user`` supplies an opaque id; never collect emails or IPs.
            "user_info": True,
        }
        if not settings.sentry_send_pii:
            # Mirror the old "never send PII" default: turn off automatic
            # cookies, headers, bodies, query strings, DB snapshots and queues.
            data_collection.update(
                {
                    "cookies": {"mode": "off"},
                    "http_headers": {"request": {"mode": "off"}},
                    "http_bodies": [],
                    "url_query_params": {"mode": "off"},
                    "graphql": {"document": False, "variables": False},
                    "database_query_data": False,
                    "queues": False,
                    "stack_frame_variables": False,
                    "frame_context_lines": 0,
                    "mcp": {"inputs": False, "outputs": False},
                }
            )
        kwargs["data_collection"] = data_collection
    # enable_tracing existed in SDK 2.x; in 3.x tracing is always on.
    if major and major < 3:
        kwargs["enable_tracing"] = True
    try:
        sentry_sdk.init(**kwargs)
        status["enabled"] = True
        status["reason"] = f"sending traces to Sentry ({settings.sentry_environment})"
        log.info("Sentry initialised for environment=%s", settings.sentry_environment)
        capture_log(
            "info",
            "ProofRoute Sentry SDK initialized",
            attributes={
                "proofroute.environment": settings.sentry_environment,
                "proofroute.release": settings.sentry_release,
                "proofroute.traces_sample_rate": settings.sentry_traces_sample_rate,
            },
        )
    except Exception as exc:  # pragma: no cover - configuration error path
        status["reason"] = f"Sentry initialisation failed: {exc}"
        log.warning("Sentry init failed: %s", exc)
    return status


SENTRY_STATUS: dict[str, Any] = {
    "available": SENTRY_AVAILABLE,
    "enabled": False,
    "environment": settings.sentry_environment,
    "release": settings.sentry_release,
    "sample_rate": settings.sentry_traces_sample_rate,
    "reason": "not initialised",
}


def release_for_mode(mode: str) -> str:
    """Separate Sentry releases for the before and after versions."""
    if mode in ("baseline", "before"):
        return "proofroute@before"
    if mode in ("evidence_first", "after"):
        return "proofroute@after"
    return settings.sentry_release


def _tracing_enabled() -> bool:
    """True only after a successful Sentry SDK init with a DSN.

    The SDK can return no-op spans even without a client.  Those spans carry a
    process-wide propagation trace id, which must never be adopted as the id of
    a local run: every run needs its own trace.  Gating on a successful init
    keeps the local mirror honest when Sentry is not configured.
    """
    return bool(SENTRY_AVAILABLE and settings.sentry_enabled and SENTRY_STATUS.get("enabled"))


@dataclass
class SpanHandle:
    session: "TraceSession"
    span_id: str
    sentry_span: Any = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def set(self, key: str, value: Any) -> None:
        coerced = _coerce(value)
        if coerced is None:
            return
        self.attributes[key] = coerced
        if self.sentry_span is not None:
            try:
                self.sentry_span.set_attribute(key, coerced)
            except Exception:  # pragma: no cover - defensive
                pass

    def set_many(self, values: dict[str, Any]) -> None:
        for key, value in values.items():
            self.set(key, value)

    def mark_error(self, message: str | None = None) -> None:
        if self.sentry_span is not None:
            try:
                self.sentry_span.status = "error"
                if message:
                    self.sentry_span.set_attribute("sentry.status.message", message[:500])
            except Exception:  # pragma: no cover
                pass


@dataclass
class TraceSession:
    """One trace. Spans are mirrored locally with the same shape as Sentry's."""

    kind: str
    query: str
    task_id: str
    mode: str
    conversation_id: str = field(default_factory=lambda: f"conv_{uuid.uuid4().hex[:24]}")
    user_id: str = field(default_factory=lambda: settings.demo_user_id)
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    root_span_id: str | None = None
    spans: list[dict[str, Any]] = field(default_factory=list)
    tags: dict[str, Any] = field(default_factory=dict)
    event_ids: list[str] = field(default_factory=list)
    started_at: float = field(default_factory=time.time)
    _started_perf: float = field(default_factory=time.perf_counter)
    _stack: list[str] = field(default_factory=list)

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._started_perf) * 1000.0

    def parent_id(self) -> str | None:
        return self._stack[-1] if self._stack else None

    def add_span(self, record: dict[str, Any]) -> None:
        self.spans.append(record)

    def tree(self) -> list[dict[str, Any]]:
        return self.spans

    def summary(self) -> dict[str, Any]:
        return {
            "trace_id": self.trace_id,
            "conversation_id": self.conversation_id,
            "span_count": len(self.spans),
            "sentry_url": settings.trace_url(self.trace_id),
            "sentry_enabled": settings.sentry_enabled,
            "events": len(self.event_ids),
        }


def _attach_identity(session: TraceSession) -> None:
    """Attach conversation + user identity to the current Sentry scope.

    Conversations group spans by ``gen_ai.conversation.id``; the user column is
    populated from ``set_user``.  Both are no-ops when Sentry is not configured.
    """
    if not _tracing_enabled():
        return
    try:
        sentry_sdk.ai.set_conversation_id(session.conversation_id)
    except Exception:  # pragma: no cover - older SDKs without sentry_sdk.ai
        log.debug("Could not set Sentry conversation id", exc_info=True)
    try:
        sentry_sdk.set_user({"id": session.user_id})
    except Exception:  # pragma: no cover - defensive
        log.debug("Could not set Sentry user", exc_info=True)


def new_session(
    *,
    kind: str,
    query: str,
    task_id: str,
    mode: str,
    conversation_id: str | None = None,
    user_id: str | None = None,
) -> TraceSession:
    session = TraceSession(
        kind=kind,
        query=query,
        task_id=task_id,
        mode=mode,
        conversation_id=conversation_id or f"conv_{uuid.uuid4().hex[:24]}",
        user_id=user_id or settings.demo_user_id,
    )
    _attach_identity(session)
    return session


@contextmanager
def span(
    session: TraceSession,
    op: str,
    name: str,
    attributes: dict[str, Any] | None = None,
    *,
    status: str | None = None,
) -> Iterator[SpanHandle]:
    """Create a Sentry span and a matching local mirror record."""
    attrs = _clean_attributes(attributes)
    attrs.setdefault("sentry.op", op)
    attrs.setdefault("proofroute.release", release_for_mode(session.mode))
    # Every AI span carries the conversation id so Sentry can group the run
    # into the Conversations timeline even with manual instrumentation.
    if op.startswith("gen_ai."):
        attrs.setdefault("gen_ai.conversation.id", session.conversation_id)
    local_span_id = uuid.uuid4().hex[:16]
    parent_span_id = session.parent_id()
    if parent_span_id is None and session.root_span_id is None:
        session.root_span_id = local_span_id

    start_ms = session.elapsed_ms()
    started = time.perf_counter()
    sentry_span = None
    if _tracing_enabled():
        try:
            sentry_span = sentry_sdk.start_span(name=name, attributes=attrs)
            trace_id = getattr(sentry_span, "trace_id", None)
            if trace_id and not session.spans:
                session.trace_id = trace_id
        except Exception as exc:  # pragma: no cover - defensive
            log.debug("Could not start Sentry span: %s", exc)
            sentry_span = None

    handle = SpanHandle(session=session, span_id=local_span_id, sentry_span=sentry_span, attributes=attrs)
    session._stack.append(local_span_id)
    final_status = status
    try:
        if sentry_span is not None:
            try:
                sentry_span.__enter__()
            except Exception:  # pragma: no cover
                pass
        yield handle
    except Exception as exc:
        final_status = "error"
        handle.mark_error(repr(exc))
        handle.set("error.type", type(exc).__name__)
        raise
    finally:
        if sentry_span is not None:
            try:
                if final_status:
                    sentry_span.status = final_status
                sentry_span.__exit__(None, None, None)
            except Exception:  # pragma: no cover
                pass
        if session._stack and session._stack[-1] == local_span_id:
            session._stack.pop()
        else:  # pragma: no cover - defensive
            session._stack = [s for s in session._stack if s != local_span_id]
        end_ms = session.elapsed_ms()
        session.add_span(
            {
                "span_id": local_span_id,
                "parent_span_id": parent_span_id,
                "op": op,
                "name": name,
                "start_ms": round(start_ms, 3),
                "end_ms": round(end_ms, 3),
                "status": final_status,
                "duration_ms": round(max(0.0, end_ms - start_ms), 3),
                "attributes": dict(handle.attributes),
                "sentry_span_id": getattr(sentry_span, "span_id", None) if sentry_span else None,
            }
        )


def public_spans(session: TraceSession) -> list[dict[str, Any]]:
    """Strip internal Sentry ids and return a stable, tree-friendly order."""
    result = []
    for record in sorted(
        session.spans, key=lambda item: (item["start_ms"], -(item["end_ms"] - item["start_ms"]))
    ):
        clean = {k: v for k, v in record.items() if k != "sentry_span_id"}
        result.append(clean)
    return result


def set_tag(session: TraceSession, key: str, value: Any) -> None:
    session.tags[key] = value


def metric(name: str, value: float, *, attributes: dict[str, Any] | None = None) -> None:
    """Emit a Sentry metric, guarded so the app runs without a DSN."""
    if not SENTRY_AVAILABLE or not settings.sentry_enabled:
        return
    cleaned = {k: v for k, v in (attributes or {}).items() if isinstance(v, (str, int, float, bool))}
    try:  # pragma: no cover - requires a configured DSN
        sentry_sdk.metrics.count(name, value, attributes=cleaned)
    except TypeError:  # pragma: no cover - older signature
        try:
            sentry_sdk.metrics.count(name, value)
        except Exception:
            pass
    except Exception:
        pass


def metric_distribution(
    name: str, value: float, *, unit: str | None = None, attributes: dict[str, Any] | None = None
) -> None:
    if not SENTRY_AVAILABLE or not settings.sentry_enabled:
        return
    cleaned = {k: v for k, v in (attributes or {}).items() if isinstance(v, (str, int, float, bool))}
    try:  # pragma: no cover
        sentry_sdk.metrics.distribution(name, value, unit=unit, attributes=cleaned)
    except Exception:
        pass


def capture_log(
    level: str,
    message: str,
    *,
    attributes: dict[str, Any] | None = None,
) -> None:
    """Emit a high-signal structured log without adding PII or content."""
    if not SENTRY_AVAILABLE or not settings.sentry_enabled:
        return
    cleaned = {
        key: value
        for key, value in (attributes or {}).items()
        if isinstance(value, (str, int, float, bool))
    }
    try:
        logger_method = getattr(sentry_sdk.logger, level)
        logger_method(message, attributes=cleaned)
    except Exception:
        log.debug("Could not capture Sentry log", exc_info=True)


def capture_message(
    session: TraceSession,
    message: str,
    *,
    level: str = "warning",
    fingerprint: list[str] | None = None,
    tags: dict[str, Any] | None = None,
    extra: dict[str, Any] | None = None,
) -> str | None:
    if not SENTRY_AVAILABLE or not settings.sentry_enabled:
        return None
    event_id: str | None = None
    try:  # pragma: no cover - requires a configured DSN
        with sentry_sdk.new_scope() as scope:
            try:
                scope.set_release(release_for_mode(session.mode))
            except Exception:  # pragma: no cover - defensive
                pass
            scope.set_tags(
                {
                    "proofroute.mode": session.mode,
                    "proofroute.version": release_for_mode(session.mode).split("@")[-1],
                    "proofroute.task_id": session.task_id,
                    "proofroute.agent.version": AGENT_VERSION,
                    **(tags or {}),
                }
            )
            scope.set_context(
                "proofroute",
                {
                    "trace_id": session.trace_id,
                    "mode": session.mode,
                    "task_id": session.task_id,
                    "query": session.query[:300],
                },
            )
            for key, value in (extra or {}).items():
                scope.set_extra(key, value)
            event_id = sentry_sdk.capture_message(
                message,
                level=level,
                fingerprint=fingerprint or ["proofroute", "agent"],
            )
        if event_id:
            session.event_ids.append(event_id)
    except Exception as exc:  # pragma: no cover - defensive
        log.debug("Could not capture Sentry message: %s", exc)
    return event_id


def capture_exception(exc: BaseException, *, tags: dict[str, Any] | None = None) -> None:
    if not SENTRY_AVAILABLE or not settings.sentry_enabled:
        return
    try:  # pragma: no cover
        with sentry_sdk.new_scope() as scope:
            for key, value in (tags or {}).items():
                scope.set_tag(key, value)
            sentry_sdk.capture_exception(exc)
    except Exception:
        pass


def report_verdict_event(
    session: TraceSession,
    *,
    verdict: Any,
    task_title: str,
    blocked: bool,
) -> str | None:
    """Send a grouped issue for an ungrounded claim.

    Baseline: an error, because an unsupported claim was shown to the user.
    Evidence-first: a warning, because the guardrail blocked it.  The
    fingerprint groups each failure class per task instead of creating noise
    for every single run.
    """
    claim = verdict.claim
    if blocked:
        level = "warning"
        message = f"Guardrail blocked an unsupported claim: {claim.requirement[:120]}"
        fingerprint = ["proofroute", "guardrail-blocked", session.task_id]
    else:
        level = "error"
        message = f"Unsupported claim presented to the user: {claim.requirement[:120]}"
        fingerprint = ["proofroute", "unsupported-claim", session.task_id]

    return capture_message(
        session,
        message,
        level=level,
        fingerprint=fingerprint,
        tags={
            "proofroute.claim.status": verdict.status,
            "proofroute.source.doc_id": claim.doc_id or "none",
            "proofroute.claim.blocked": str(blocked).lower(),
            "proofroute.task": task_title,
        },
        extra={
            "claim": {
                "requirement": claim.requirement,
                "reason": claim.reason,
                "doc_id": claim.doc_id,
                "section_id": claim.section_id,
                "quote": (claim.quote or "")[:800],
                "asserted_confidence": claim.asserted_confidence,
                "evidence_confidence": verdict.evidence_confidence,
                "status_reason": verdict.status_reason,
                "checks": [
                    {"name": c.name, "passed": c.passed, "detail": c.detail}
                    for c in verdict.checks
                ],
            },
            "policy": {
                "task_id": session.task_id,
                "mode": session.mode,
                "agent_version": AGENT_VERSION,
                "processed_at": session.started_at,
            },
        },
    )
