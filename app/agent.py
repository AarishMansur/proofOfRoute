"""One shared agent pipeline, two provenance handoffs.

Both the baseline and the evidence-first agent run the same stages:

    request -> planner -> source retrieval -> claim extraction
            -> provenance handoff -> verifier -> finalizer

The experiment isolates a single difference.  The evidence-first handoff
preserves the extractor's structured provenance (document id, section id,
verbatim quote, requirement key).  The baseline handoff uses a display packet
that looks complete to the finalizer but silently drops those fields.  The
finalizer then resolves the source title to a document and presents the
requirement without the evidence that would make it verifiable.

The shared verifier is the evidence gate.  It is deliberately independent of
how a claim was produced, so the comparison is fair: same retrieval, same
extractor, same verifier, one lossy handoff.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import sqlite3
import time
import uuid
from typing import Any

from . import AGENT_VERSION, db, telemetry
from .config import settings
from .llm import (
    LLMClient,
    LLMError,
    LLMFormatError,
    LLMResult,
    extraction_prompt,
    planner_prompt,
)
from .retrieval import current_requirement_keys, retrieve
from .seed import TASK_BY_ID, Task
from .types import Claim, ProvenanceReceipt, Verdict
from .verifier import audit_claim

log = logging.getLogger("proofroute.agent")

DISCLAIMER = (
    "This is a technical demonstration using synthetic/public documents. "
    "It is not official advice."
)
POLICY_RULES = [
    "The quote must appear verbatim in the cited section.",
    "The passage must support the claim without adding numbers or months.",
    "The source must be current and inside the freshness window.",
    "The source must be primary (official), not a forum, blog, or guidance note.",
]
PIPELINE_STAGES = [
    "planner",
    "source_retrieval",
    "claim_extraction",
    "provenance_handoff",
    "verifier",
    "finalizer",
]
HANDOFF_FIELDS = ["doc_id", "section_id", "quote", "requirement_key"]
MODE_ALIASES = {"before": "baseline", "after": "evidence_first"}
_VERSION_BY_MODE = {
    "baseline": "before",
    "evidence_first": "after",
    "compare": "compare",
    "benchmark": "benchmark",
}


def normalize_mode(mode: str) -> str:
    """Map the public before/after names onto the canonical internal modes."""
    return MODE_ALIASES.get(mode, mode)


def version_for_mode(mode: str) -> str:
    return _VERSION_BY_MODE.get(normalize_mode(mode), mode)
LOSSY_HANDOFF_NOTE = (
    "The handoff packet carried the requirement and source title, but dropped "
    "doc_id, section_id, and the verbatim quote. The finalizer resolved the "
    "title to a document and could not recover the evidence."
)


def _text(value: Any, limit: int = 300) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned[:limit]


def _confidence(value: Any, default: float = 0.75) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def _resolve_citation(conn: sqlite3.Connection, title: str | None) -> str | None:
    if not title:
        return None
    needle = re.sub(r"\s+", " ", title).strip().lower()
    if len(needle) < 8:
        return None
    for doc in db.load_documents(conn):
        candidate = doc.title.strip().lower()
        if needle == candidate or (needle in candidate and len(needle) >= 12) or (
            candidate in needle and len(candidate) >= 12
        ):
            return doc.id
    return None


def _enrich_claims(conn: sqlite3.Connection, claims: list[Claim]) -> None:
    """Attach section ids and requirement keys when the model omitted them."""
    for claim in claims:
        if claim.section_id:
            section = db.get_section(conn, claim.section_id)
            if section:
                claim.requirement_key = claim.requirement_key or section.requirement_key
                claim.doc_id = claim.doc_id or section.doc_id
                continue
        if not claim.doc_id and claim.source_title:
            resolved = _resolve_citation(conn, claim.source_title)
            if resolved:
                claim.doc_id = resolved
        if claim.doc_id and not claim.section_id and claim.quote:
            normalized = re.sub(r"\s+", " ", claim.quote).strip().lower()
            for section in db.load_sections(conn, doc_ids=[claim.doc_id]):
                if normalized and normalized in re.sub(r"\s+", " ", section.text).lower():
                    claim.section_id = section.id
                    claim.requirement_key = claim.requirement_key or section.requirement_key
                    break


def _attach_receipts(conn: sqlite3.Connection, claims: list[Claim]) -> None:
    """Attach a typed provenance receipt to every extracted claim."""
    for claim in claims:
        document = db.get_document(conn, claim.doc_id) if claim.doc_id else None
        claim.receipt = ProvenanceReceipt.from_claim(claim, document)


def _claims_from_payload(
    payload: dict[str, Any],
    *,
    fallback_confidence: float,
    origin: str,
    max_items: int,
) -> tuple[list[Claim], str, str]:
    raw_claims = payload.get("claims")
    if not isinstance(raw_claims, list):
        raise LLMFormatError("The model response has no 'claims' array.")
    claims: list[Claim] = []
    for index, raw in enumerate(raw_claims[: max_items * 2], start=1):
        if not isinstance(raw, dict):
            continue
        requirement = _text(raw.get("requirement"), 240)
        if len(requirement) < 4:
            continue
        doc_id = raw.get("doc_id") if isinstance(raw.get("doc_id"), str) else None
        section_id = raw.get("section_id") if isinstance(raw.get("section_id"), str) else None
        quote = raw.get("quote")
        quote = _text(quote, 2000) if isinstance(quote, str) and quote.strip() else None
        claim_origin = raw.get("origin")
        if claim_origin not in {"retrieval", "model_memory", "prior_knowledge"}:
            claim_origin = origin
        claims.append(
            Claim(
                id=f"C{index}",
                requirement=requirement,
                reason=_text(raw.get("reason"), 500) or "The model gave no reason.",
                asserted_confidence=_confidence(
                    raw.get("asserted_confidence"), fallback_confidence
                ),
                doc_id=doc_id or None,
                section_id=section_id or None,
                quote=quote,
                source_title=_text(raw.get("source_title"), 240) or None,
                requirement_key=(
                    raw.get("requirement_key")
                    if isinstance(raw.get("requirement_key"), str)
                    else None
                ),
                origin=claim_origin,
            )
        )
        if len(claims) >= max_items:
            break
    if not claims:
        raise LLMFormatError("The model returned no usable checklist items.")
    headline = _text(payload.get("headline"), 140)
    summary = _text(payload.get("summary"), 700)
    return claims, headline, summary


def _payload_from(result: LLMResult) -> dict[str, Any]:
    """Return the structured payload from either provider shape."""
    data = result.data
    if isinstance(data, dict) and "choices" not in data:
        return data
    return result.json()


def _call_model(
    session: telemetry.TraceSession,
    *,
    client: LLMClient,
    purpose: str,
    system: str,
    user: str,
    context: dict[str, Any],
    agent_name: str,
    task: Task,
) -> tuple[LLMResult, bool]:
    """Call the model, falling back to the deterministic provider on failure."""
    input_messages = [{"role": "user", "parts": [{"type": "text", "content": user}]}]
    attributes: dict[str, Any] = {
        "sentry.op": "gen_ai.chat",
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": client.provider,
        "gen_ai.request.model": client.model,
        "gen_ai.agent.name": agent_name,
        "gen_ai.pipeline.name": "proofroute",
        "gen_ai.request.temperature": settings.llm_temperature,
        "gen_ai.request.max_tokens": settings.llm_max_tokens,
        "proofroute.llm.purpose": purpose,
        "proofroute.stage": purpose,
        "proofroute.task.id": task.id,
    }
    if settings.trace_content:
        attributes["gen_ai.system_instructions"] = system
        attributes["gen_ai.input.messages"] = json.dumps(input_messages, ensure_ascii=False)

    try:
        with telemetry.span(
            session, "gen_ai.chat", f"chat {client.model}", attributes
        ) as handle:
            result = client.complete(
                purpose=purpose, system=system, user=user, context=context
            )
            handle.set_many(
                {
                    "gen_ai.response.model": result.model,
                    "gen_ai.usage.input_tokens": result.input_tokens,
                    "gen_ai.usage.output_tokens": result.output_tokens,
                    "gen_ai.usage.total_tokens": result.total_tokens,
                    "gen_ai.response.finish_reasons": json.dumps(["stop"]),
                    "proofroute.llm.latency_ms": result.latency_ms,
                }
            )
            if settings.trace_content:
                handle.set(
                    "gen_ai.output.messages",
                    json.dumps(
                        [
                            {
                                "role": "assistant",
                                "parts": [{"type": "text", "content": result.text}],
                            }
                        ],
                        ensure_ascii=False,
                    ),
                )
            return result, False
    except Exception as exc:
        telemetry.capture_exception(
            exc,
            tags={
                "proofroute.mode": session.mode,
                "proofroute.task_id": session.task_id,
                "proofroute.failure": "llm_call",
            },
        )
        log.warning("Model call failed, using the synthetic provider: %s", exc)
        fallback = LLMClient(force_synthetic=True)
        fallback_attributes = {
            **attributes,
            "sentry.op": "gen_ai.chat",
            "gen_ai.provider.name": "synthetic",
            "gen_ai.request.model": fallback.model,
            "proofroute.llm.fallback": True,
            "proofroute.llm.fallback_reason": type(exc).__name__,
        }
        with telemetry.span(
            session, "gen_ai.chat", f"chat {fallback.model} (fallback)", fallback_attributes
        ) as handle:
            result = fallback.complete(
                purpose=purpose, system=system, user=user, context=context
            )
            handle.set_many(
                {
                    "gen_ai.response.model": result.model,
                    "gen_ai.usage.input_tokens": result.input_tokens,
                    "gen_ai.usage.output_tokens": result.output_tokens,
                    "gen_ai.usage.total_tokens": result.total_tokens,
                    "proofroute.llm.fallback": True,
                }
            )
        return result, True


def _plan_request(
    conn: sqlite3.Connection,
    session: telemetry.TraceSession,
    *,
    client: LLMClient,
    task: Task,
    query: str,
    agent_name: str,
) -> tuple[dict[str, Any], LLMResult, bool]:
    """Run the shared planner and return a plan packet for both agents."""
    keys = current_requirement_keys(conn, task.id)
    system, user = planner_prompt(query, task.title, keys)
    result, fallback = _call_model(
        session,
        client=client,
        purpose="planner",
        system=system,
        user=user,
        context={"conn": conn, "task_id": task.id, "query": query},
        agent_name=agent_name,
        task=task,
    )
    payload = _payload_from(result)
    planned = payload.get("requirement_keys")
    if not isinstance(planned, list):
        planned = keys
    planned = [item for item in planned if isinstance(item, str)] or keys
    plan = {
        "retrieval_query": _text(payload.get("retrieval_query"), 500) or query,
        "requirement_keys": keys,
        "model_requirement_keys": planned,
        "notes": _text(payload.get("notes"), 500),
        "max_claims": settings.max_checklist_items,
    }
    return plan, result, fallback


def _lossy_display_packet(claim: Claim) -> dict[str, Any]:
    """Schema drift in the baseline handoff.

    The packet looks complete to the finalizer because it has a requirement and
    a source title.  It is not complete: the structured evidence fields are
    gone.  There is deliberately no validation alarm here -- that silence is the
    bug the trace is meant to expose.
    """
    return {
        "id": claim.id,
        "requirement": claim.requirement,
        "reason": claim.reason,
        "source_title": claim.source_title,
        "asserted_confidence": claim.asserted_confidence,
        "origin": claim.origin,
    }


def _claim_from_packet(packet: dict[str, Any]) -> Claim:
    receipt = None
    raw_receipt = packet.get("receipt")
    if isinstance(raw_receipt, dict):
        allowed = set(ProvenanceReceipt.__dataclass_fields__)
        receipt = ProvenanceReceipt(
            **{key: raw_receipt[key] for key in allowed if key in raw_receipt}
        )
    return Claim(
        id=_text(packet.get("id"), 20) or "C?",
        requirement=_text(packet.get("requirement"), 240),
        reason=_text(packet.get("reason"), 500) or "The handoff supplied no reason.",
        asserted_confidence=_confidence(packet.get("asserted_confidence"), 0.75),
        doc_id=packet.get("doc_id") if isinstance(packet.get("doc_id"), str) else None,
        section_id=(
            packet.get("section_id") if isinstance(packet.get("section_id"), str) else None
        ),
        quote=(
            _text(packet.get("quote"), 2000)
            if isinstance(packet.get("quote"), str) and packet.get("quote").strip()
            else None
        ),
        source_title=_text(packet.get("source_title"), 240) or None,
        requirement_key=(
            packet.get("requirement_key")
            if isinstance(packet.get("requirement_key"), str)
            else None
        ),
        origin=_text(packet.get("origin"), 40) or "retrieval",
        provenance_note=_text(packet.get("provenance_note"), 500) or None,
        receipt=receipt,
    )


def serialize_claims(claims: list[Claim]) -> list[dict[str, Any]]:
    """Serialize claims (with their provenance receipts) into packets."""
    return [claim.to_dict() for claim in claims]


def drop_provenance_field(
    packets: list[dict[str, Any]], field: str = "evidence_hash"
) -> list[dict[str, Any]]:
    """Deterministically remove one provenance field from every packet."""
    dropped = copy.deepcopy(packets)
    for packet in dropped:
        receipt = packet.get("receipt")
        if not isinstance(receipt, dict):
            continue
        if field == "evidence_hash":
            receipt["evidence_hash"] = ""
        elif field == "source_id":
            receipt["source_id"] = ""
            packet["doc_id"] = None
        elif field == "section_id":
            receipt["section_id"] = ""
            packet["section_id"] = None
        elif field == "quote":
            receipt["evidence_text"] = ""
            receipt["evidence_hash"] = ""
            packet["quote"] = None
        else:
            raise ValueError(f"Unknown provenance field: {field}")
    return dropped


def deserialize_claims(packets: list[dict[str, Any]]) -> list[Claim]:
    return [_claim_from_packet(packet) for packet in packets]


def handoff_claims(claims: list[Claim], version: str) -> list[Claim]:
    """Pure provenance handoff shared by both versions.

    The before version deterministically drops the evidence hash during
    serialization; the after version preserves every receipt field.  Neither
    path uses randomness, and neither raises on the damaged receipt — the
    verifier is what catches it in the after version.
    """
    packets = serialize_claims(claims)
    if version_for_mode(version) == "before":
        packets = drop_provenance_field(packets, "evidence_hash")
    return deserialize_claims(packets)


plan_request = _plan_request


def verify_claims(
    conn: sqlite3.Connection, claims: list[Claim], as_of: Any = None
) -> list[Verdict]:
    """Run the independent verifier over claims (used outside the live spans)."""
    return [audit_claim(conn, claim, as_of=as_of) for claim in claims]


def build_action_plan(checklist: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turn the finalized checklist into an ordered, executable action plan."""
    plan = []
    for index, item in enumerate(checklist, start=1):
        claim = item.get("claim") or {}
        receipt = (item.get("evidence") or {}).get("receipt") or {}
        plan.append(
            {
                "step": index,
                "claim_id": claim.get("id"),
                "requirement": item.get("requirement"),
                "status": item.get("status"),
                "source_id": receipt.get("source_id") or claim.get("doc_id"),
                "section_id": receipt.get("section_id") or claim.get("section_id"),
            }
        )
    return plan


def _handoff_claims(
    conn: sqlite3.Connection,
    session: telemetry.TraceSession,
    *,
    claims: list[Claim],
    mode: str,
    agent_name: str,
    task: Task,
) -> tuple[list[Claim], dict[str, Any]]:
    """Serialize and rehydrate the extractor's claims.

    The evidence-first handoff is a lossless round-trip.  The baseline handoff
    is a lossy display packet; the finalizer can recover a document id from the
    title but not the section id or the quote.
    """
    with_provenance = sum(
        1 for claim in claims if claim.doc_id and claim.section_id and claim.quote
    )
    source_backed = sum(1 for claim in claims if claim.origin != "prior_knowledge")
    attributes: dict[str, Any] = {
        "sentry.op": "gen_ai.execute_tool",
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.agent.name": agent_name,
        "gen_ai.tool.name": "handoff_provenance",
        "gen_ai.tool.description": (
            "Serialize extracted claims for the finalizer and rehydrate their provenance."
        ),
        "gen_ai.tool.call.arguments": json.dumps(
            {"claims": len(claims), "mode": mode, "required_fields": HANDOFF_FIELDS}
        ),
        "proofroute.task.id": task.id,
        "proofroute.handoff.mode": (
            "provenance_preserved" if mode == "evidence_first" else "lossy_display_packet"
        ),
        "proofroute.handoff.claims_in": len(claims),
    }
    with telemetry.span(
        session,
        "gen_ai.execute_tool",
        "execute_tool handoff_provenance",
        attributes,
        status="error" if mode == "baseline" else None,
    ) as handle:
        if mode == "evidence_first":
            packets = serialize_claims(claims)
            rehydrated = deserialize_claims(packets)
            source_receipts = [
                claim.receipt
                for claim in rehydrated
                if claim.receipt is not None and claim.origin != "prior_knowledge"
            ]
            receipts_complete = sum(1 for receipt in source_receipts if receipt.complete)
            receipts = source_receipts
            report = {
                "mode": "provenance_preserved",
                "claims_in": len(claims),
                "claims_out": len(rehydrated),
                "fields_required": list(HANDOFF_FIELDS),
                "fields_dropped": [],
                "claims_with_provenance": with_provenance,
                "claims_without_provenance": len(claims) - with_provenance,
                "provenance_preserved": with_provenance,
                "provenance_lost": 0,
                "doc_ids_recovered_by_title": 0,
                "quotes_recovered": 0,
                "silent": False,
                "version": "after",
                "evidence_hash_dropped": False,
                "receipt_fields_dropped": [],
                "receipts_complete": receipts_complete,
                "receipts_validated": bool(receipts) and receipts_complete == len(receipts),
                "provenance_completeness": (
                    round(receipts_complete / len(receipts), 3) if receipts else 0.0
                ),
                "note": "The handoff preserved the extractor's structured provenance.",
            }
        else:
            packets = [_lossy_display_packet(claim) for claim in claims]
            rehydrated = []
            recovered = 0
            for packet, original in zip(packets, claims):
                doc_id = _resolve_citation(conn, original.source_title)
                if doc_id:
                    recovered += 1
                claim = Claim(
                    id=original.id,
                    requirement=original.requirement,
                    reason=original.reason,
                    asserted_confidence=original.asserted_confidence,
                    doc_id=doc_id,
                    section_id=None,
                    quote=None,
                    source_title=original.source_title,
                    requirement_key=None,
                    origin=original.origin,
                    provenance_note=LOSSY_HANDOFF_NOTE,
                )
                document = db.get_document(conn, doc_id) if doc_id else None
                claim.receipt = ProvenanceReceipt.from_claim(claim, document)
                rehydrated.append(claim)
            report = {
                "mode": "lossy_display_packet",
                "claims_in": len(claims),
                "claims_out": len(rehydrated),
                "fields_required": list(HANDOFF_FIELDS),
                "fields_dropped": list(HANDOFF_FIELDS),
                "claims_with_provenance": 0,
                "claims_without_provenance": len(claims),
                "provenance_preserved": 0,
                "provenance_lost": source_backed,
                "doc_ids_recovered_by_title": recovered,
                "quotes_recovered": 0,
                "silent": True,
                "version": "before",
                "evidence_hash_dropped": True,
                "receipt_fields_dropped": ["section_id", "evidence_text", "evidence_hash"],
                "receipts_complete": 0,
                "receipts_validated": False,
                "provenance_completeness": 0.0,
                "note": (
                    "The display packet carried the requirement and source title only. "
                    "The finalizer recovered document ids by title but had no section id "
                    "or verbatim quote to send to the verifier."
                ),
            }
            handle.mark_error(
                "Provenance fields dropped during handoff: "
                + ", ".join(HANDOFF_FIELDS)
            )
            telemetry.capture_message(
                session,
                f"Provenance lost during internal handoff for {task.title}",
                level="warning",
                fingerprint=["proofroute", "handoff-provenance-loss", task.id],
                tags={
                    "proofroute.handoff.mode": "lossy_display_packet",
                    "proofroute.handoff.silent": "true",
                    "proofroute.task": task.title,
                },
                extra={
                    "handoff": report,
                    "fields_dropped": list(HANDOFF_FIELDS),
                    "claims": len(claims),
                    "source_backed_claims": source_backed,
                },
            )

        before_receipt = next(
            (
                claim.receipt
                for claim in claims
                if claim.receipt is not None and claim.origin != "prior_knowledge"
            ),
            None,
        )
        after_receipt = next(
            (claim.receipt for claim in rehydrated if claim.receipt is not None), None
        )
        handle.set_many(
            {
                "gen_ai.tool.call.result": json.dumps(
                    {
                        "claims_out": report["claims_out"],
                        "provenance_preserved": report["provenance_preserved"],
                        "provenance_lost": report["provenance_lost"],
                        "fields_dropped": report["fields_dropped"],
                    }
                ),
                "proofroute.handoff.claims_out": report["claims_out"],
                "proofroute.handoff.provenance_preserved": report[
                    "provenance_preserved"
                ],
                "proofroute.handoff.provenance_lost": report["provenance_lost"],
                "proofroute.handoff.fields_dropped": report["fields_dropped"],
                "proofroute.handoff.doc_ids_recovered_by_title": report[
                    "doc_ids_recovered_by_title"
                ],
                "proofroute.handoff.quotes_recovered": report["quotes_recovered"],
                "proofroute.handoff.silent": report["silent"],
                "proofroute.version": report["version"],
                "proofroute.stage": "provenance_handoff",
                "proofroute.release": telemetry.release_for_mode(mode),
                "proofroute.provenance.complete": report["receipts_validated"],
                "proofroute.provenance.loss_detected": report["evidence_hash_dropped"],
                "proofroute.provenance.missing_fields": json.dumps(
                    after_receipt.missing_fields() if after_receipt else []
                ),
                "proofroute.provenance.source_id_before": (
                    before_receipt.source_id if before_receipt and before_receipt.source_id else "missing"
                ),
                "proofroute.provenance.source_id_after": (
                    after_receipt.source_id if after_receipt and after_receipt.source_id else "missing"
                ),
                "proofroute.provenance.hash_before": (
                    before_receipt.evidence_hash
                    if before_receipt and before_receipt.evidence_hash
                    else "missing"
                ),
                "proofroute.provenance.hash_after": (
                    after_receipt.evidence_hash
                    if after_receipt and after_receipt.evidence_hash
                    else "missing"
                ),
                "proofroute.provenance.receipts_validated": report["receipts_validated"],
                "proofroute.provenance.completeness": report["provenance_completeness"],
            }
        )
    return rehydrated, report


def _verdict_item(verdict: Verdict) -> dict[str, Any]:
    item = verdict.to_dict()
    item.update(
        {
            "id": verdict.claim.id,
            "requirement": verdict.claim.requirement,
            "reason": verdict.claim.reason,
            "origin": verdict.claim.origin,
            "provenance_note": verdict.claim.provenance_note,
        }
    )
    return item


def _counts(verdicts: list[Verdict]) -> dict[str, int]:
    counts = {"total": len(verdicts), "VERIFIED": 0, "UNSUPPORTED": 0, "STALE": 0, "NEEDS_REVIEW": 0}
    for verdict in verdicts:
        counts[verdict.status] = counts.get(verdict.status, 0) + 1
    return counts


def _coverage(
    conn: sqlite3.Connection, task_id: str, verdicts: list[Verdict]
) -> dict[str, Any]:
    required = current_requirement_keys(conn, task_id)
    verified_keys = {
        v.claim.requirement_key
        for v in verdicts
        if v.status == "VERIFIED" and v.claim.requirement_key
    }
    covered = [key for key in required if key in verified_keys]
    return {
        "required_keys": len(required),
        "verified_keys": covered,
        "missing_keys": [key for key in required if key not in verified_keys],
        "rate": round(len(covered) / len(required), 3) if required else 1.0,
    }


def _confidence_stats(verdicts: list[Verdict]) -> dict[str, Any]:
    if not verdicts:
        return {
            "asserted_mean": 0.0,
            "evidence_mean": 0.0,
            "overconfidence_gap": 0.0,
            "unsupported_asserted_mean": 0.0,
            "unsupported_evidence_mean": 0.0,
        }
    asserted = sum(v.claim.asserted_confidence for v in verdicts) / len(verdicts)
    evidence = sum(v.evidence_confidence for v in verdicts) / len(verdicts)
    unsupported = [v for v in verdicts if v.status == "UNSUPPORTED"]
    unsupported_asserted = (
        sum(v.claim.asserted_confidence for v in unsupported) / len(unsupported)
        if unsupported
        else 0.0
    )
    unsupported_evidence = (
        sum(v.evidence_confidence for v in unsupported) / len(unsupported)
        if unsupported
        else 0.0
    )
    return {
        "asserted_mean": round(asserted, 3),
        "evidence_mean": round(evidence, 3),
        "overconfidence_gap": round(asserted - evidence, 3),
        "unsupported_asserted_mean": round(unsupported_asserted, 3),
        "unsupported_evidence_mean": round(unsupported_evidence, 3),
        "unsupported_gap": round(unsupported_asserted - unsupported_evidence, 3),
    }


def _policy() -> dict[str, Any]:
    return {
        "disclaimer": DISCLAIMER,
        "freshness_months": settings.freshness_months,
        "min_scope_confidence": settings.min_scope_confidence,
        "rules": POLICY_RULES,
        "synthetic_corpus": True,
    }


def finalize_checklist(
    verdicts: list[Verdict],
    *,
    mode: str,
    task: Task,
    counts: dict[str, int],
    model_headline: str | None = None,
    model_summary: str | None = None,
) -> dict[str, Any]:
    """Apply the mode's finalization policy to verifierdicts.

    Baseline presents every claim, including unsupported ones (that is the
    silent failure).  The after version never lets an unverifiable claim
    reach the checklist: UNSUPPORTED items are withheld for review.
    """
    mode = normalize_mode(mode)
    if mode == "baseline":
        checklist = [_verdict_item(v) for v in verdicts]
        summary = model_summary or f"Checklist for {task.title.lower()}."
        summary += (
            f" Independent audit: {counts['VERIFIED']} verified, "
            f"{counts['STALE']} stale, {counts['UNSUPPORTED']} unsupported, "
            f"{counts['NEEDS_REVIEW']} "
            f"{'needs' if counts['NEEDS_REVIEW'] == 1 else 'need'} review."
        )
        return {
            "checklist": checklist,
            "refused_items": [],
            "refused": False,
            "refusal": None,
            "headline": f"{task.short} checklist",
            "summary": summary,
        }

    checklist = [_verdict_item(v) for v in verdicts if v.status != "UNSUPPORTED"]
    refused_items = [_verdict_item(v) for v in verdicts if v.status == "UNSUPPORTED"]
    refused = not checklist
    headline = model_headline or f"{task.short} checklist under evidence review"
    if refused:
        summary = (
            "No candidate requirement survived verification, so the agent refused to "
            "produce a checklist."
        )
        refusal = {
            "reason": "Every candidate requirement failed evidence verification.",
            "confidence": round(
                sum(v.evidence_confidence for v in verdicts) / max(1, len(verdicts)),
                3,
            ),
            "uncovered_terms": [],
            "hard_terms": [],
            "suggestions": list(task.samples[:2]),
            "what_would_help": (
                "Retry with a request the selected corpus covers, or add a public source "
                "document to the corpus."
            ),
        }
    else:
        refused_n = len(refused_items)
        stale_n = counts["STALE"]
        review_n = counts["NEEDS_REVIEW"]
        summary = (
            f"{counts['VERIFIED']} of {counts['total']} candidate requirements were verified "
            f"against current primary sources. "
            f"{refused_n} unsupported claim{' was' if refused_n == 1 else 's were'} refused; "
            f"{stale_n} source{' is' if stale_n == 1 else 's are'} stale and "
            f"{review_n} {'needs' if review_n == 1 else 'need'} human review."
        )
        refusal = None
    return {
        "checklist": checklist,
        "refused_items": refused_items,
        "refused": refused,
        "refusal": refusal,
        "headline": headline,
        "summary": summary,
    }


def _refusal_answer(
    task: Task,
    retrieval: Any,
    *,
    mode: str,
    plan: dict[str, Any],
    provider: str,
    model: str,
    span_handle: telemetry.SpanHandle | None = None,
) -> dict[str, Any]:
    refusal = {
        "reason": retrieval.reason,
        "confidence": round(retrieval.confidence, 3),
        "uncovered_terms": retrieval.uncovered,
        "hard_terms": retrieval.hard_terms,
        "suggestions": list(task.samples[:2]),
        "what_would_help": (
            "Upload or select a public document that covers this request, or rephrase it using "
            "the services described in the selected corpus."
        ),
    }
    return {
        "headline": "I can't verify a checklist for this request",
        "summary": (
            "The scope guard stopped before generating requirements. No checklist is shown "
            "because the selected corpus does not support one."
        ),
        "task_id": task.id,
        "task_title": task.title,
        "mode": mode,
        "version": version_for_mode(mode),
        "refused": True,
        "refusal": refusal,
        "action_plan": [],
        "checklist": [],
        "refused_items": [],
        "counts": {
            "total": 0,
            "VERIFIED": 0,
            "UNSUPPORTED": 0,
            "STALE": 0,
            "NEEDS_REVIEW": 0,
        },
        "confidence": _confidence_stats([]),
        "coverage": {"required_keys": 0, "verified_keys": [], "missing_keys": [], "rate": 0.0},
        "policy": _policy(),
        "provenance": {
            "provider": provider,
            "model": model,
            "fallback": False,
            "retrieval": retrieval.to_dict(),
            "pipeline": {
                "stages": ["planner", "source_retrieval", "scope_guard", "refusal"],
                "planner": plan,
                "extraction": None,
                "handoff": None,
                "verifier": {"claims": 0, "statuses": {}},
                "finalizer": {"presented": 0, "withheld": 0, "refused": True},
            },
        },
    }


def run_agent(
    conn: sqlite3.Connection,
    *,
    query: str,
    task_id: str,
    mode: str,
    session: telemetry.TraceSession,
    as_of: Any | None = None,
    persist: bool = False,
) -> dict[str, Any]:
    """Run one agent path inside an existing trace session."""
    mode = normalize_mode(mode)
    task = TASK_BY_ID[task_id]
    agent_name = "ProofRoute Evidence Agent" if mode == "evidence_first" else "ProofRoute Baseline Agent"
    started = time.perf_counter()
    span_start = len(session.spans)
    model_calls = 0
    client = LLMClient()
    fallback_used = False
    usage_in = 0
    usage_out = 0

    root_attributes: dict[str, Any] = {
        "sentry.op": "gen_ai.invoke_agent",
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.agent.name": agent_name,
        "gen_ai.pipeline.name": "proofroute",
        "gen_ai.request.model": client.model,
        "gen_ai.provider.name": client.provider,
        "proofroute.mode": mode,
        "proofroute.version": version_for_mode(mode),
        "proofroute.release": telemetry.release_for_mode(mode),
        "proofroute.stage": "invoke_agent",
        "proofroute.task.id": task.id,
        "proofroute.task.title": task.title,
        "proofroute.agent.version": AGENT_VERSION,
        "proofroute.freshness_months": settings.freshness_months,
        "proofroute.query.chars": len(query),
        "proofroute.pipeline.shared": True,
        "proofroute.pipeline.stages": PIPELINE_STAGES,
    }
    if settings.trace_content:
        root_attributes["gen_ai.input.messages"] = json.dumps(
            [{"role": "user", "parts": [{"type": "text", "content": query}]}],
            ensure_ascii=False,
        )

    with telemetry.span(
        session, "gen_ai.invoke_agent", f"invoke_agent {agent_name}", root_attributes
    ) as root:
        # 1. Planner -- the same plan for both agents.
        plan, planner_result, planner_fallback = _plan_request(
            conn,
            session,
            client=client,
            task=task,
            query=query,
            agent_name=agent_name,
        )
        usage_in += planner_result.input_tokens
        usage_out += planner_result.output_tokens
        model_calls += 2 if planner_fallback else 1
        fallback_used = fallback_used or planner_fallback
        root.set_many(
            {
                "proofroute.plan.retrieval_query": plan["retrieval_query"],
                "proofroute.plan.requirement_keys": plan["requirement_keys"],
                "proofroute.plan.max_claims": plan["max_claims"],
                "proofroute.plan.notes": plan["notes"],
            }
        )

        # 2. Source retrieval -- the same corpus search for both agents.
        with telemetry.span(
            session,
            "gen_ai.execute_tool",
            "execute_tool search_synthetic_corpus",
            {
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": "search_synthetic_corpus",
                "gen_ai.tool.description": (
                    "Lexical retrieval over synthetic government-service documents."
                ),
                "gen_ai.tool.call.arguments": json.dumps(
                    {
                        "query": plan["retrieval_query"],
                        "task_id": task_id,
                        "top_k": 20,
                    }
                ),
                "proofroute.stage": "source_retrieval",
                "proofroute.task.id": task.id,
            },
        ) as tool:
            retrieval = retrieve(conn, task_id, plan["retrieval_query"], top_k=20)
            tool.set(
                "gen_ai.tool.call.result",
                json.dumps(
                    {
                        "sections": len(retrieval.sections),
                        "confidence": round(retrieval.confidence, 3),
                        "in_scope": retrieval.in_scope,
                        "top_documents": [s.document.id for s in retrieval.sections[:5]],
                    }
                ),
            )
            tool.set("proofroute.retrieval.confidence", round(retrieval.confidence, 3))
            tool.set("proofroute.retrieval.sections", len(retrieval.sections))
            tool.set("proofroute.retrieval.uncovered_terms", json.dumps(retrieval.uncovered))

        # 3. Scope guard -- both agents refuse the same out-of-scope requests.
        with telemetry.span(
            session,
            "gen_ai.execute_tool",
            "execute_tool check_request_scope",
            {
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": "check_request_scope",
                "gen_ai.tool.description": "Guardrail that refuses unsupported requests.",
                "proofroute.stage": "scope_guard",
                "gen_ai.tool.call.arguments": json.dumps(
                    {"query": query, "task_id": task_id}
                ),
                "proofroute.scope.in_scope": retrieval.in_scope,
                "proofroute.scope.confidence": round(retrieval.confidence, 3),
                "proofroute.scope.reason": retrieval.reason,
                "proofroute.scope.uncovered_terms": json.dumps(retrieval.uncovered),
            },
        ) as guard:
            guard.set(
                "gen_ai.tool.call.result",
                json.dumps(
                    {
                        "in_scope": retrieval.in_scope,
                        "confidence": round(retrieval.confidence, 3),
                        "reason": retrieval.reason,
                    }
                ),
            )

        if not retrieval.in_scope:
            root.set("proofroute.answer.refused", True)
            root.set("proofroute.refusal.reason", retrieval.reason)
            root.set("proofroute.handoff.mode", "not_reached")
            answer = _refusal_answer(
                task,
                retrieval,
                mode=mode,
                plan=plan,
                provider=client.provider,
                model=client.model,
            )
            telemetry.capture_message(
                session,
                f"Scope guard refused an out-of-scope request for {task.title}",
                level="warning",
                fingerprint=["proofroute", "scope-refusal", task.id],
                tags={
                    "proofroute.scope.in_scope": "false",
                    "proofroute.retrieval.confidence": round(retrieval.confidence, 3),
                },
                extra={
                    "query": query,
                    "reason": retrieval.reason,
                    "uncovered_terms": retrieval.uncovered,
                    "hard_terms": retrieval.hard_terms,
                },
            )
            telemetry.metric(
                "proofroute.refusals",
                1,
                attributes={"mode": mode, "reason": "scope", "task_id": task.id},
            )
            root.set_many(
                {
                    "proofroute.claims.total": 0,
                    "proofroute.answer.refused": True,
                    "proofroute.grounding.rate": 0.0,
                    "proofroute.pipeline.stages": answer["provenance"]["pipeline"][
                        "stages"
                    ],
                    "gen_ai.output.messages": json.dumps(
                        [
                            {
                                "role": "assistant",
                                "parts": [{"type": "text", "content": answer["summary"]}],
                            }
                        ]
                    ),
                }
            )
            duration_ms = int((time.perf_counter() - started) * 1000)
            return {
                "run_id": f"run_{uuid.uuid4().hex[:12]}",
                "mode": mode,
                "version": version_for_mode(mode),
                "task_id": task.id,
                "query": query,
                "answer": answer,
                "metrics": {
                    "counts": answer["counts"],
                    "grounding_rate": 0.0,
                    "refused": True,
                    "refused_items": 0,
                    "version": version_for_mode(mode),
                    "model_calls": model_calls,
                    "tool_calls": sum(
                        1
                        for span in session.spans[span_start:]
                        if span.get("op") == "gen_ai.execute_tool"
                    ),
                    "tokens": {"input": usage_in, "output": usage_out},
                    "coverage": answer["coverage"],
                    "confidence": answer["confidence"],
                    "duration_ms": duration_ms,
                    "provider": client.provider,
                    "model": client.model,
                    "fallback": planner_fallback,
                    "retrieval_confidence": round(retrieval.confidence, 3),
                },
                "duration_ms": duration_ms,
                "provider": client.provider,
                "model": client.model,
            }

        # 4. Claim extraction -- the same extractor for both agents.
        system, user = extraction_prompt(retrieval, plan["retrieval_query"])
        result, extraction_fallback = _call_model(
            session,
            client=client,
            purpose="extraction",
            system=system,
            user=user,
            context={
                "conn": conn,
                "task_id": task_id,
                "query": query,
                "retrieval": retrieval,
                "max_items": settings.max_checklist_items,
            },
            agent_name=agent_name,
            task=task,
        )
        usage_in += result.input_tokens
        usage_out += result.output_tokens
        model_calls += 2 if extraction_fallback else 1
        fallback_used = fallback_used or extraction_fallback
        if fallback_used:
            root.set("proofroute.llm.fallback", True)

        payload = _payload_from(result)
        claims, model_headline, model_summary = _claims_from_payload(
            payload,
            fallback_confidence=0.78,
            origin="retrieval",
            max_items=settings.max_checklist_items,
        )
        _enrich_claims(conn, claims)
        _attach_receipts(conn, claims)
        origins: dict[str, int] = {}
        for claim in claims:
            origins[claim.origin] = origins.get(claim.origin, 0) + 1
        extraction_stats = {
            "claims": len(claims),
            "with_full_provenance": sum(
                1 for claim in claims if claim.doc_id and claim.section_id and claim.quote
            ),
            "receipts_complete": sum(
                1 for claim in claims if claim.receipt is not None and claim.receipt.complete
            ),
            "origins": origins,
        }
        root.set_many(
            {
                "proofroute.claims.candidates": len(claims),
                "proofroute.extraction.claims": len(claims),
                "proofroute.extraction.with_provenance": extraction_stats[
                    "with_full_provenance"
                ],
                "proofroute.extraction.origins": origins,
            }
        )

        # 5. Provenance handoff -- the only intentional difference.
        claims, handoff_report = _handoff_claims(
            conn,
            session,
            claims=claims,
            mode=mode,
            agent_name=agent_name,
            task=task,
        )
        root.set_many(
            {
                "proofroute.handoff.mode": handoff_report["mode"],
                "proofroute.handoff.provenance_preserved": handoff_report[
                    "provenance_preserved"
                ],
                "proofroute.handoff.provenance_lost": handoff_report["provenance_lost"],
                "proofroute.handoff.fields_dropped": handoff_report["fields_dropped"],
            }
        )

        # 6. Verifier -- the same evidence gate for both agents.
        verdicts: list[Verdict] = []
        with telemetry.span(
            session,
            "gen_ai.execute_tool",
            "execute_tool audit_claims",
            {
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": "audit_claims",
                "gen_ai.tool.description": (
                    "Check every claim against its cited passage, currency, and authority."
                ),
                "gen_ai.tool.call.arguments": json.dumps(
                    {"claims": len(claims), "freshness_months": settings.freshness_months}
                ),
                "proofroute.stage": "verification",
                "proofroute.task.id": task.id,
            },
        ) as audit_span:
            for claim in claims:
                with telemetry.span(
                    session,
                    "gen_ai.execute_tool",
                    "execute_tool verify_claim_evidence",
                    {
                        "sentry.op": "gen_ai.execute_tool",
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.agent.name": agent_name,
                        "gen_ai.tool.name": "verify_claim_evidence",
                        "gen_ai.tool.description": (
                            "Resolve the citation, locate the verbatim quote, and classify the claim."
                        ),
                        "gen_ai.tool.call.arguments": json.dumps(
                            {
                                "claim_id": claim.id,
                                "doc_id": claim.doc_id,
                                "section_id": claim.section_id,
                                "requirement": claim.requirement[:200],
                            }
                        ),
                        "proofroute.claim.id": claim.id,
                        "proofroute.claim.requirement": claim.requirement,
                        "proofroute.claim.asserted_confidence": claim.asserted_confidence,
                        "proofroute.claim.origin": claim.origin,
                        "proofroute.claim.provenance": (
                            claim.provenance_note or "preserved"
                        ),
                        "proofroute.source.doc_id": claim.doc_id or "none",
                    },
                ) as claim_span:
                    verdict = audit_claim(conn, claim, as_of=as_of)
                    verdicts.append(verdict)
                    failed = [c.name for c in verdict.checks if not c.passed]
                    receipt_info = verdict.evidence.get("receipt") or {}
                    claim_span.set("proofroute.stage", "verification")
                    claim_span.set_many(
                        {
                            "gen_ai.tool.call.result": json.dumps(
                                {
                                    "status": verdict.status,
                                    "reason": verdict.status_reason,
                                    "evidence_confidence": verdict.evidence_confidence,
                                    "checks_failed": failed,
                                }
                            ),
                            "proofroute.claim.status": verdict.status,
                            "proofroute.claim.evidence_confidence": verdict.evidence_confidence,
                            "proofroute.claim.confidence_gap": round(
                                claim.asserted_confidence - verdict.evidence_confidence, 3
                            ),
                            "proofroute.checks.failed": json.dumps(failed),
                            "proofroute.checks.passed": sum(1 for c in verdict.checks if c.passed),
                            "proofroute.status.reason": verdict.status_reason,
                            "proofroute.source.id": receipt_info.get("source_id") or claim.doc_id or "missing",
                            "proofroute.source.version": receipt_info.get("source_version") or "",
                            "proofroute.source.evidence_hash": receipt_info.get("evidence_hash") or "missing",
                            "proofroute.source.hash_matches": bool(receipt_info.get("hash_matches")),
                            "proofroute.source.freshness": receipt_info.get("freshness") or "unknown",
                            "proofroute.provenance.complete": bool(receipt_info.get("complete")),
                            "proofroute.provenance.missing_fields": json.dumps(
                                receipt_info.get("missing_fields") or []
                            ),
                        }
                    )
                    if verdict.status == "UNSUPPORTED":
                        claim_span.mark_error(verdict.status_reason)

            counts = _counts(verdicts)
            audit_span.set_many(
                {
                    "gen_ai.tool.call.result": json.dumps(counts),
                    "proofroute.claims.verified": counts["VERIFIED"],
                    "proofroute.claims.unsupported": counts["UNSUPPORTED"],
                    "proofroute.claims.stale": counts["STALE"],
                    "proofroute.claims.needs_review": counts["NEEDS_REVIEW"],
                }
            )

        counts = _counts(verdicts)
        confidence = _confidence_stats(verdicts)
        coverage = _coverage(conn, task.id, verdicts)

        # 7. Finalizer -- the shared answer assembly, with mode-specific policy.
        with telemetry.span(
            session,
            "gen_ai.execute_tool",
            "execute_tool finalize_answer",
            {
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": "finalize_answer",
                "gen_ai.tool.description": (
                    "Assemble the checklist from the verified claims and report the audit."
                ),
                "gen_ai.tool.call.arguments": json.dumps(
                    {
                        "mode": mode,
                        "claims": counts["total"],
                        "handoff": handoff_report["mode"],
                    }
                ),
                "proofroute.task.id": task.id,
            },
        ) as finalizer_span:
            finalized = finalize_checklist(
                verdicts,
                mode=mode,
                task=task,
                counts=counts,
                model_headline=model_headline,
                model_summary=model_summary,
            )
            checklist = finalized["checklist"]
            refused_items = finalized["refused_items"]
            refused = finalized["refused"]
            refusal = finalized["refusal"]
            headline = finalized["headline"]
            summary = finalized["summary"]
            finalizer_span.set("proofroute.stage", "finalizer")

            finalizer_span.set_many(
                {
                    "gen_ai.tool.call.result": json.dumps(
                        {
                            "presented": len(checklist),
                            "withheld": len(refused_items),
                            "refused": refused,
                        }
                    ),
                    "proofroute.finalizer.presented": len(checklist),
                    "proofroute.finalizer.withheld": len(refused_items),
                    "proofroute.finalizer.refused": refused,
                    "proofroute.finalizer.handoff": handoff_report["mode"],
                    "proofroute.finalizer.blocked": bool(
                        mode == "evidence_first" and (refused or refused_items)
                    ),
                    "proofroute.answer.refused": refused,
                    "proofroute.provenance.loss_detected": handoff_report[
                        "evidence_hash_dropped"
                    ],
                }
            )

        with telemetry.span(
            session,
            "gen_ai.execute_tool",
            "execute_tool build_action_plan",
            {
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": agent_name,
                "gen_ai.tool.name": "build_action_plan",
                "gen_ai.tool.description": "Order the finalized checklist into an executable action plan.",
                "gen_ai.tool.call.arguments": json.dumps({"items": len(checklist)}),
                "proofroute.stage": "build_action_plan",
                "proofroute.task.id": task.id,
            },
        ) as plan_span:
            action_plan = build_action_plan(checklist)
            plan_span.set_many(
                {
                    "gen_ai.tool.call.result": json.dumps({"steps": len(action_plan)}),
                    "proofroute.action_plan.steps": len(action_plan),
                }
            )

        answer = {
            "headline": headline,
            "summary": summary,
            "task_id": task.id,
            "task_title": task.title,
            "mode": mode,
            "version": version_for_mode(mode),
            "action_plan": action_plan,
            "refused": refused,
            "refusal": refusal,
            "checklist": checklist,
            "refused_items": refused_items,
            "counts": counts,
            "confidence": confidence,
            "coverage": coverage,
            "policy": _policy(),
            "provenance": {
                "provider": result.provider,
                "model": result.model,
                "fallback": fallback_used,
                "retrieval": retrieval.to_dict(),
                "pipeline": {
                    "stages": PIPELINE_STAGES,
                    "planner": plan,
                    "extraction": extraction_stats,
                    "handoff": handoff_report,
                    "verifier": {
                        "claims": counts["total"],
                        "statuses": counts,
                    },
                    "finalizer": {
                        "presented": len(checklist),
                        "withheld": len(refused_items),
                        "refused": refused,
                    },
                },
            },
        }

        # Grouped Sentry issues for every claim that could not be supported.
        for verdict in verdicts:
            if verdict.status == "UNSUPPORTED":
                telemetry.report_verdict_event(
                    session,
                    verdict=verdict,
                    task_title=task.title,
                    blocked=mode == "evidence_first",
                )

        grounding_rate = (
            round(counts["VERIFIED"] / counts["total"], 3) if counts["total"] else 0.0
        )
        root.set_many(
            {
                "proofroute.claims.total": counts["total"],
                "proofroute.claims.verified": counts["VERIFIED"],
                "proofroute.claims.unsupported": counts["UNSUPPORTED"],
                "proofroute.claims.stale": counts["STALE"],
                "proofroute.claims.needs_review": counts["NEEDS_REVIEW"],
                "proofroute.grounding.rate": grounding_rate,
                "proofroute.version": version_for_mode(mode),
                "proofroute.provenance_losses": handoff_report["provenance_lost"],
                "proofroute.provenance_completeness": handoff_report[
                    "provenance_completeness"
                ],
                "proofroute.finalizer.blocked": bool(
                    mode == "evidence_first" and (refused or refused_items)
                ),
                "proofroute.coverage.rate": coverage["rate"],
                "proofroute.confidence.asserted_mean": confidence["asserted_mean"],
                "proofroute.confidence.evidence_mean": confidence["evidence_mean"],
                "proofroute.confidence.overconfidence_gap": confidence["overconfidence_gap"],
                "proofroute.refused.items": len(refused_items),
                "proofroute.answer.refused": refused,
                "proofroute.provider": result.provider,
                "proofroute.model": result.model,
                "proofroute.llm.fallback": fallback_used,
                "proofroute.retrieval.confidence": (
                    round(retrieval.confidence, 3) if retrieval else None
                ),
                "gen_ai.usage.input_tokens": usage_in,
                "gen_ai.usage.output_tokens": usage_out,
                "gen_ai.usage.total_tokens": usage_in + usage_out,
                "gen_ai.output.messages": json.dumps(
                    [
                        {
                            "role": "assistant",
                            "parts": [{"type": "text", "content": summary}],
                        }
                    ],
                    ensure_ascii=False,
                ),
            }
        )

        # Sentry metrics keep dashboards useful even when nobody opens a trace.
        for status_name in ("VERIFIED", "UNSUPPORTED", "STALE", "NEEDS_REVIEW"):
            if counts.get(status_name):
                telemetry.metric(
                    "proofroute.claims",
                    counts[status_name],
                    attributes={
                        "status": status_name,
                        "mode": mode,
                        "task_id": task.id,
                    },
                )
        telemetry.metric_distribution(
            "proofroute.grounding_rate",
            grounding_rate,
            unit="ratio",
            attributes={"mode": mode, "task_id": task.id},
        )
        telemetry.metric_distribution(
            "proofroute.overconfidence_gap",
            confidence["overconfidence_gap"],
            unit="ratio",
            attributes={"mode": mode, "task_id": task.id},
        )
        if refused or refused_items:
            telemetry.metric(
                "proofroute.refusals",
                max(1, len(refused_items)),
                attributes={"mode": mode, "reason": "evidence", "task_id": task.id},
            )

        duration_ms = int((time.perf_counter() - started) * 1000)
        telemetry.metric_distribution(
            "proofroute.run_duration",
            duration_ms,
            unit="millisecond",
            attributes={"mode": mode, "provider": result.provider},
        )
        return {
            "run_id": f"run_{uuid.uuid4().hex[:12]}",
            "mode": mode,
            "version": version_for_mode(mode),
            "task_id": task.id,
            "query": query,
            "answer": answer,
            "metrics": {
                "counts": counts,
                "grounding_rate": grounding_rate,
                "refused": refused,
                "refused_items": len(refused_items),
                "version": version_for_mode(mode),
                "provenance_losses": handoff_report["provenance_lost"],
                "provenance_completeness": handoff_report["provenance_completeness"],
                "model_calls": model_calls,
                "tool_calls": sum(
                    1
                    for span in session.spans[span_start:]
                    if span.get("op") == "gen_ai.execute_tool"
                ),
                "coverage": coverage,
                "confidence": confidence,
                "duration_ms": duration_ms,
                "provider": result.provider,
                "model": result.model,
                "fallback": fallback_used,
                "tokens": {"input": usage_in, "output": usage_out},
                "retrieval_confidence": (
                    round(retrieval.confidence, 3) if retrieval else None
                ),
                "handoff": handoff_report,
                "extraction": extraction_stats,
            },
            "duration_ms": duration_ms,
            "provider": result.provider,
            "model": result.model,
        }


def _run_record(
    *,
    mode: str,
    task_id: str,
    query: str,
    answer: dict[str, Any],
    metrics: dict[str, Any],
    duration_ms: int,
    provider: str,
    model: str,
    session: telemetry.TraceSession,
    group_id: str | None = None,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    return {
        "id": f"run_{uuid.uuid4().hex[:16]}",
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "task_id": task_id,
        "mode": mode,
        "version": version_for_mode(mode),
        "query": query,
        "trace_id": session.trace_id,
        "group_id": group_id,
        "duration_ms": duration_ms,
        "provider": provider,
        "model": model,
        "answer": answer,
        "metrics": metrics,
        "spans": telemetry.public_spans(session),
        "sentry_url": settings.trace_url(session.trace_id),
    }


def execute_single(
    conn: sqlite3.Connection,
    *,
    query: str,
    task_id: str,
    mode: str,
    as_of: Any | None = None,
    conversation_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    mode = normalize_mode(mode)
    session = telemetry.new_session(
        kind="agent",
        query=query,
        task_id=task_id,
        mode=mode,
        conversation_id=conversation_id,
        user_id=user_id,
    )
    started = time.perf_counter()
    result = run_agent(
        conn,
        query=query,
        task_id=task_id,
        mode=mode,
        session=session,
        as_of=as_of,
    )
    duration = int((time.perf_counter() - started) * 1000)
    run = _run_record(
        mode=mode,
        task_id=task_id,
        query=query,
        answer=result["answer"],
        metrics={**result["metrics"], "trace": session.summary()},
        duration_ms=duration,
        provider=result["provider"],
        model=result["model"],
        session=session,
    )
    db.save_run(conn, run, run["spans"])
    telemetry.capture_log(
        "info",
        "ProofRoute agent run completed",
        attributes={
            "proofroute.kind": "agent",
            "proofroute.mode": mode,
            "proofroute.task.id": task_id,
            "proofroute.trace.id": session.trace_id,
            "proofroute.duration_ms": duration,
            "proofroute.provider": result["provider"],
        },
    )
    return {**run, "sentry_url": settings.trace_url(session.trace_id)}


def execute_compare(
    conn: sqlite3.Connection,
    *,
    query: str,
    task_id: str,
    as_of: Any | None = None,
    conversation_id: str | None = None,
    user_id: str | None = None,
) -> dict[str, Any]:
    task = TASK_BY_ID[task_id]
    session = telemetry.new_session(
        kind="compare",
        query=query,
        task_id=task_id,
        mode="compare",
        conversation_id=conversation_id,
        user_id=user_id,
    )
    started = time.perf_counter()
    with telemetry.span(
        session,
        "gen_ai.invoke_agent",
        "invoke_agent ProofRoute Comparison",
        {
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": "ProofRoute Comparison",
            "gen_ai.pipeline.name": "proofroute-comparison",
            "proofroute.mode": "compare",
            "proofroute.task.id": task.id,
            "gen_ai.input.messages": json.dumps(
                [{"role": "user", "parts": [{"type": "text", "content": query}]}]
            ),
        },
    ) as root:
        baseline = run_agent(
            conn, query=query, task_id=task_id, mode="baseline", session=session, as_of=as_of
        )
        evidence = run_agent(
            conn, query=query, task_id=task_id, mode="evidence_first", session=session, as_of=as_of
        )
        b = baseline["metrics"]
        e = evidence["metrics"]
        b_handoff = b.get("handoff", {})
        e_handoff = e.get("handoff", {})
        comparison = {
            "verified_delta": e["counts"]["VERIFIED"] - b["counts"]["VERIFIED"],
            "unsupported_presented_baseline": b["counts"]["UNSUPPORTED"],
            "unsupported_presented_evidence": sum(
                1
                for item in evidence["answer"].get("checklist", [])
                if item.get("status") == "UNSUPPORTED"
            ),
            "refused_baseline": (
                len(baseline["answer"]["refused_items"])
                + (1 if baseline["answer"].get("refused") else 0)
            ),
            "refused_evidence": (
                len(evidence["answer"]["refused_items"])
                + (1 if evidence["answer"].get("refused") else 0)
            ),
            "coverage_baseline": b["coverage"]["rate"],
            "coverage_evidence": e["coverage"]["rate"],
            "overconfidence_gap_baseline": b["confidence"]["unsupported_gap"],
            "overconfidence_gap_evidence": e["confidence"]["unsupported_gap"],
            "grounding_delta": round(e["grounding_rate"] - b["grounding_rate"], 3),
            "provenance_preserved_baseline": b_handoff.get(
                "provenance_preserved", 0
            ),
            "provenance_preserved_evidence": e_handoff.get(
                "provenance_preserved", 0
            ),
            "handoff_fields_dropped_baseline": b_handoff.get("fields_dropped", []),
            "handoff_fields_dropped_evidence": e_handoff.get("fields_dropped", []),
            "provenance_losses_before": b_handoff.get("provenance_lost", 0),
            "provenance_losses_after": e_handoff.get("provenance_lost", 0),
            "provenance_completeness_before": b_handoff.get("provenance_completeness", 0.0),
            "provenance_completeness_after": e_handoff.get("provenance_completeness", 0.0),
            "median_latency_before": b.get("duration_ms", 0),
            "median_latency_after": e.get("duration_ms", 0),
        }
        refused_n = len(evidence["answer"]["refused_items"])
        summary = (
            f"Baseline verified {b['counts']['VERIFIED']} of {b['counts']['total']} claims; "
            f"evidence-first verified {e['counts']['VERIFIED']} of {e['counts']['total']} and "
            f"refused {refused_n} unsupported claim{'s' if refused_n != 1 else ''}."
        )
        answer = {
            "headline": "Baseline vs evidence-first",
            "summary": summary,
            "task_id": task.id,
            "task_title": task.title,
            "mode": "compare",
            "version": "compare",
            "baseline": baseline["answer"],
            "evidence_first": evidence["answer"],
            "comparison": comparison,
            "counts": evidence["answer"]["counts"],
            "policy": _policy(),
        }
        root.set_many(
            {
                "proofroute.comparison.verified_delta": comparison["verified_delta"],
                "proofroute.comparison.coverage_baseline": comparison["coverage_baseline"],
                "proofroute.comparison.coverage_evidence": comparison["coverage_evidence"],
                "proofroute.comparison.unsupported_baseline": comparison[
                    "unsupported_presented_baseline"
                ],
                "proofroute.comparison.refused_evidence": comparison["refused_evidence"],
                "proofroute.comparison.provenance_preserved_baseline": comparison[
                    "provenance_preserved_baseline"
                ],
                "proofroute.comparison.provenance_preserved_evidence": comparison[
                    "provenance_preserved_evidence"
                ],
                "gen_ai.output.messages": json.dumps(
                    [{"role": "assistant", "parts": [{"type": "text", "content": summary}]}]
                ),
            }
        )

    duration = int((time.perf_counter() - started) * 1000)
    metrics = {
        "baseline": baseline["metrics"],
        "evidence_first": evidence["metrics"],
        "comparison": comparison,
        "duration_ms": duration,
        "trace": session.summary(),
    }
    run = _run_record(
        mode="compare",
        task_id=task_id,
        query=query,
        answer=answer,
        metrics=metrics,
        duration_ms=duration,
        provider=f"{baseline['provider']}+{evidence['provider']}",
        model=f"{baseline['model']} | {evidence['model']}",
        session=session,
    )
    db.save_run(conn, run, run["spans"])
    telemetry.capture_log(
        "info",
        "ProofRoute comparison completed",
        attributes={
            "proofroute.kind": "compare",
            "proofroute.mode": "compare",
            "proofroute.task.id": task_id,
            "proofroute.trace.id": session.trace_id,
            "proofroute.duration_ms": duration,
            "proofroute.verified_delta": comparison["verified_delta"],
        },
    )
    return {**run, "sentry_url": settings.trace_url(session.trace_id)}
