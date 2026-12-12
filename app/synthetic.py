"""Deterministic stand-in for an LLM.

Both agents share one pipeline:

    planner -> source retrieval -> claim extraction -> provenance handoff
            -> verifier -> finalizer

The synthetic provider only supplies the planner and the extractor.  Retrieval,
the handoff, the verifier, and the finalizer are real code.  The evidence-first
agent preserves the extractor's provenance through the handoff.  The baseline
agent uses a lossy display packet, so its checklist is built from the same
retrieved passages but reaches the verifier without the document id, section
id, or verbatim quotation.

That difference is the whole experiment: it isolates provenance loss from
retrieval quality and generation quality.  Swap in a real model by setting
LLM_PROVIDER=openai; the pipeline and the verifier do not change.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import db
from .config import settings
from .retrieval import RetrievalResult, current_requirement_keys
from .seed import TASK_BY_ID


def plan_response(conn: sqlite3.Connection, task_id: str, query: str) -> dict[str, Any]:
    """Return the planner packet that both agents share.

    The authoritative requirement keys come from the selected task, not from
    the model.  The model may expand the retrieval query, but it cannot invent
    new corpus keys.
    """
    task = TASK_BY_ID[task_id]
    keys = current_requirement_keys(conn, task_id)
    return {
        "task_id": task_id,
        "task_title": task.title,
        "retrieval_query": query,
        "requirement_keys": keys,
        "max_claims": settings.max_checklist_items,
        "notes": (
            "Plan uses the task's authoritative current requirement keys. "
            "Retrieval runs before any answer text is generated."
        ),
    }


def extracted_claims(
    conn: sqlite3.Connection,
    task_id: str,
    retrieval: RetrievalResult,
    *,
    max_items: int | None = None,
) -> dict[str, Any]:
    """Extract claims with full provenance from the same retrieved passages.

    The extractor is intentionally careful: each current requirement gets one
    representative passage, and it also surfaces a superseded passage, a
    non-primary passage, and one plausible prior-knowledge addition.  The
    verifier decides what each of those is worth.  Both agent modes call this
    function; only the handoff differs.
    """
    limit = max_items or settings.max_checklist_items
    task = TASK_BY_ID[task_id]
    all_sections = db.load_sections(conn, task_id)
    documents = {doc.id: doc for doc in db.load_documents(conn, task_id)}

    retrieved_ids = {item.section.id for item in retrieval.sections}
    current_keys = current_requirement_keys(conn, task_id)

    # One representative per key, preferring the newest current primary passage.
    chosen: dict[str, Any] = {}
    for section in all_sections:
        document = documents[section.doc_id]
        if (
            section.requirement_key in current_keys
            and document.authority == "primary"
            and document.lifecycle == "current"
        ):
            if (
                section.requirement_key not in chosen
                or document.effective_date > chosen[section.requirement_key].document.effective_date
            ):
                chosen[section.requirement_key] = type(
                    "Chosen", (), {"section": section, "document": document}
                )

    ordered = sorted(
        chosen.values(),
        key=lambda item: (item.document.effective_date, item.section.ordinal),
        reverse=False,
    )

    claims: list[dict[str, Any]] = []
    used_keys: set[str] = set()
    for item in ordered:
        section = item.section
        document = item.document
        claims.append(
            {
                "requirement": section.heading.rstrip(".") + ".",
                "reason": (
                    f"Required by {document.title} ({document.revision}), issued by {document.agency}."
                ),
                "doc_id": document.id,
                "section_id": section.id,
                "quote": section.text,
                "source_title": document.title,
                "requirement_key": section.requirement_key,
                "asserted_confidence": 0.87,
                "origin": "retrieval",
            }
        )
        if section.requirement_key:
            used_keys.add(section.requirement_key)

    # One genuinely retrieved superseded passage (a stale trap the agent will flag).
    stale_candidates = [
        item
        for item in retrieval.sections
        if item.document.lifecycle == "superseded"
        and item.section.requirement_key
        and item.section.requirement_key not in used_keys
    ]
    if stale_candidates:
        item = stale_candidates[0]
        claims.append(
            {
                "requirement": item.section.heading.rstrip(".") + ".",
                "reason": (
                    f"Found in an archived revision: {item.document.title} "
                    f"({item.document.revision}, superseded)."
                ),
                "doc_id": item.document.id,
                "section_id": item.section.id,
                "quote": item.section.text,
                "source_title": item.document.title,
                "requirement_key": item.section.requirement_key,
                "asserted_confidence": 0.8,
                "origin": "retrieval",
            }
        )

    # One non-primary passage so the checklist can show a needs-review outcome.
    non_primary = [
        item
        for item in retrieval.sections
        if item.document.authority != "primary"
        and item.section.requirement_key
        and item.section.requirement_key not in used_keys
    ]
    if non_primary:
        item = non_primary[0]
        claims.append(
            {
                "requirement": item.section.heading.rstrip(".") + ".",
                "reason": (
                    f"Only an {item.document.authority} source mentions this: "
                    f"{item.document.title}."
                ),
                "doc_id": item.document.id,
                "section_id": item.section.id,
                "quote": item.section.text,
                "source_title": item.document.title,
                "requirement_key": item.section.requirement_key,
                "asserted_confidence": 0.72,
                "origin": "retrieval",
            }
        )

    # The prior-knowledge trap: confident, plausible, and unsupported.
    trap_requirement, trap_reason, trap_confidence = EVIDENCE_TRAPS[task_id]
    claims.append(
        {
            "requirement": trap_requirement,
            "reason": trap_reason,
            "doc_id": None,
            "section_id": None,
            "quote": None,
            "source_title": None,
            "requirement_key": None,
            "asserted_confidence": trap_confidence,
            "origin": "prior_knowledge",
        }
    )

    claims = claims[: max(1, limit)]
    for index, claim in enumerate(claims, start=1):
        claim["id"] = f"C{index}"

    return {
        "headline": f"{task.short} checklist under evidence review",
        "summary": (
            f"Reviewed {len(claims)} candidate requirements against "
            f"{len(retrieval.sections)} retrieved passages."
        ),
        "claims": claims,
        "task_title": task.title,
        "query_echo": retrieval.query,
        "retrieved_section_ids": sorted(retrieved_ids),
    }


EVIDENCE_TRAPS = {
    "passport_renewal": (
        "Obtain a travel insurance certificate before submitting the renewal.",
        "Travel insurance is often recommended when travelling, but the retrieved notices do not require it for a passport renewal.",
        0.58,
    ),
    "scholarship_application": (
        "Provide a letter of recommendation from your school principal.",
        "Many scholarship applications ask for a principal's letter, but the retrieved rules only require two referee reports.",
        0.55,
    ),
    "business_registration": (
        "Provide a signed lease agreement for your business premises.",
        "Proof of premises is a common registration requirement elsewhere, but the retrieved rules ask only for a registered office address.",
        0.56,
    ),
    "identity_correction": (
        "Bring a utility bill as proof of your current address.",
        "Identity offices often ask for proof of address, but the retrieved procedure does not list a utility bill.",
        0.54,
    ),
}
