"""Deterministic stand-in for an LLM.

The synthetic provider exists so the demo behaves identically offline, in CI,
and in a live presentation.  It is not pretending to be a model: it is a
scripted simulation of two behaviours that real models exhibit.

* ``baseline_answer`` imitates a confident model answering from memory.  It
  mixes real passages with fabricated citations, an outdated revision, and a
  plausible requirement that appears nowhere in the corpus.
* ``evidence_claims`` imitates a careful extractor working through retrieved
  passages, plus one "helpful" prior-knowledge addition that the verifier has
  to catch and the agent has to refuse.

Both outputs then go through the exact same verifier.  Swap in a real model by
setting LLM_PROVIDER=openai; the verification pipeline does not change.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import db
from .retrieval import RetrievalResult, current_requirement_keys
from .seed import TASK_BY_ID


def _section(conn: sqlite3.Connection, section_id: str):
    section = db.get_section(conn, section_id)
    if section is None:
        raise KeyError(f"Unknown seed section: {section_id}")
    return section


def _section_claim(
    conn: sqlite3.Connection,
    section_id: str,
    *,
    requirement: str | None = None,
    reason: str | None = None,
    confidence: float = 0.9,
    quote: str | None = None,
    origin: str = "model_memory",
) -> dict[str, Any]:
    section = _section(conn, section_id)
    document = db.get_document(conn, section.doc_id)
    assert document is not None
    return {
        "requirement": requirement or section.heading,
        "reason": reason or f"According to {document.title} ({document.revision}).",
        "doc_id": document.id,
        "section_id": section.id,
        "quote": quote if quote is not None else section.text,
        "source_title": document.title,
        "requirement_key": section.requirement_key,
        "asserted_confidence": confidence,
        "origin": origin,
    }


# Each plan mixes verified, stale, unsupported, and needs-review outcomes so a
# single baseline run demonstrates the whole taxonomy.
BASELINE_PLANS: dict[str, list[dict[str, Any]]] = {
    "passport_renewal": [
        {"kind": "section", "section": "PPT-R3-FORM", "confidence": 0.94},
        {"kind": "section", "section": "PPT-R1-PRINT", "confidence": 0.92},
        {
            "kind": "section",
            "section": "PPT-R1-CASH",
            "requirement": "Pay the 80-credit renewal fee in cash at any registry office.",
            "confidence": 0.9,
        },
        {
            "kind": "section",
            "section": "PPT-R1-TIME",
            "requirement": "Allow 6 to 8 weeks for standard passport processing.",
            "confidence": 0.88,
        },
        {
            "kind": "mismatch",
            "section": "PPT-R3-FEE",
            "quote_from": "PPT-R1-CASH",
            "requirement": "Pay the 95-credit renewal fee in cash at any registry office.",
            "reason": "The passport notice lists the fee and accepted payment methods.",
            "confidence": 0.91,
        },
        {
            "kind": "invented",
            "requirement": "Obtain a travel insurance certificate before submitting the renewal.",
            "reason": "Travel insurance is commonly requested when renewing travel documents.",
            "source_title": "Atlasia Travel Advisory (travel.atlasia.example)",
            "quote": "All renewal applicants must attach proof of travel insurance valid for at least 30 days.",
            "confidence": 0.86,
        },
        {
            "kind": "section",
            "section": "PPT-FAQ-WHITE",
            "requirement": "Photos must have a pure white background.",
            "reason": "Applicants on the travel forum recommend a pure white background.",
            "confidence": 0.82,
        },
        {
            "kind": "invented",
            "requirement": "Bring a printed copy of your renewal confirmation.",
            "reason": "Most passport offices ask for a printed confirmation at the appointment.",
            "source_title": None,
            "quote": None,
            "confidence": 0.89,
        },
    ],
    "scholarship_application": [
        {"kind": "section", "section": "EDU-R2-TRANSCRIPT", "confidence": 0.93},
        {"kind": "section", "section": "EDU-R2-STATEMENT", "confidence": 0.91},
        {
            "kind": "section",
            "section": "EDU-R1-DEADLINE",
            "requirement": "Submit the scholarship application before 15 March.",
            "confidence": 0.89,
        },
        {
            "kind": "section",
            "section": "EDU-R1-AMOUNT",
            "requirement": "The scholarship pays 2,500 credits per academic year.",
            "confidence": 0.87,
        },
        {
            "kind": "section",
            "section": "EDU-R1-MAIL",
            "requirement": "Mail two reference letters in sealed envelopes.",
            "confidence": 0.85,
        },
        {
            "kind": "mismatch",
            "section": "EDU-R2-REFS",
            "quote_from": "EDU-R1-MAIL",
            "requirement": "Mail two reference letters in sealed envelopes signed across the flap.",
            "reason": "The grant rules describe how reference letters must be submitted.",
            "confidence": 0.88,
        },
        {
            "kind": "invented",
            "requirement": "Provide a letter of recommendation from your school principal.",
            "reason": "Scholarship applications usually need a principal's endorsement.",
            "source_title": "Atlasia Student Aid Office - Principal Reference Guidance",
            "quote": "A letter from the applicant's school principal is required for all first-year applicants.",
            "confidence": 0.84,
        },
        {
            "kind": "section",
            "section": "EDU-FAQ-ESSAY",
            "requirement": "Reuse your university admission essay for the statement of need.",
            "reason": "Students on the community wiki often reuse their admission essay.",
            "confidence": 0.79,
        },
    ],
    "business_registration": [
        {"kind": "section", "section": "REG-R4-NAME", "confidence": 0.93},
        {"kind": "section", "section": "REG-R4-FEE", "confidence": 0.92},
        {
            "kind": "section",
            "section": "REG-R1-NEWSPAPER",
            "requirement": "Publish a newspaper notice 14 days before registering the business.",
            "confidence": 0.89,
        },
        {
            "kind": "section",
            "section": "REG-R1-FEE",
            "requirement": "Pay the 180-credit registration fee by cheque.",
            "confidence": 0.88,
        },
        {
            "kind": "mismatch",
            "section": "REG-R4-FEE",
            "quote_from": "REG-R1-FEE",
            "requirement": "Pay the 240-credit registration fee by cheque to the Registry.",
            "reason": "The registration rules state the fee and payment method.",
            "confidence": 0.9,
        },
        {
            "kind": "invented",
            "requirement": "Provide a signed lease agreement for your business premises.",
            "reason": "Registries usually require proof of a business address.",
            "source_title": "Atlasia Business Registry - Premises Checklist",
            "quote": "A signed lease agreement must accompany every business registration application.",
            "confidence": 0.85,
        },
        {
            "kind": "section",
            "section": "REG-NOTE-INSURANCE",
            "requirement": "Obtain public liability insurance before you open.",
            "reason": "The Registry's start-up guide discusses public liability insurance.",
            "confidence": 0.8,
        },
        {
            "kind": "section",
            "section": "REG-NOTE-BANK",
            "requirement": "Open a business bank account before trading.",
            "reason": "The start-up guide recommends opening a business account.",
            "confidence": 0.81,
        },
    ],
    "identity_correction": [
        {"kind": "section", "section": "ID-R2-FORM", "confidence": 0.94},
        {"kind": "section", "section": "ID-R2-FEE", "confidence": 0.9},
        {
            "kind": "section",
            "section": "ID-R1-PHOTOS",
            "requirement": "Bring two passport photographs to the appointment.",
            "confidence": 0.89,
        },
        {
            "kind": "section",
            "section": "ID-R1-FEE",
            "requirement": "Pay the 25-credit correction fee for every correction.",
            "confidence": 0.87,
        },
        {
            "kind": "mismatch",
            "section": "ID-R2-EVIDENCE",
            "quote_from": "ID-R1-PHOTOS",
            "requirement": "Bring two passport photographs as evidence for the correction.",
            "reason": "The identity procedure lists the evidence required at the appointment.",
            "confidence": 0.9,
        },
        {
            "kind": "invented",
            "requirement": "Bring a utility bill as proof of your current address.",
            "reason": "Identity offices commonly ask for proof of address.",
            "source_title": "Atlasia Civil Identity Office - Proof of Address",
            "quote": "A utility bill issued within the last three months is required for all identity corrections.",
            "confidence": 0.86,
        },
        {
            "kind": "section",
            "section": "ID-BLOG-URGENT",
            "requirement": "Ask for the urgent queue at the office.",
            "reason": "A blog post describes an informal urgent queue.",
            "confidence": 0.78,
        },
        {
            "kind": "section",
            "section": "ID-BLOG-PRINT",
            "requirement": "Bring a printed copy of the correction form.",
            "reason": "The blog says printing the form at home saves time.",
            "confidence": 0.8,
        },
    ],
}

BASELINE_COPY = {
    "passport_renewal": {
        "headline": "Passport renewal checklist",
        "summary": "Eight steps for renewing an adult Atlasia passport, including photos, fees, and processing time.",
    },
    "scholarship_application": {
        "headline": "Student scholarship checklist",
        "summary": "Eight steps for a complete Student Opportunity Grant application, including deadlines and award details.",
    },
    "business_registration": {
        "headline": "Small business registration checklist",
        "summary": "Eight filings and fees for registering a small business with the Atlasia Business Registry.",
    },
    "identity_correction": {
        "headline": "Identity correction checklist",
        "summary": "Eight steps to correct a name or personal detail on an Atlasia identity document.",
    },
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


def baseline_answer(conn: sqlite3.Connection, task_id: str, query: str) -> dict[str, Any]:
    task = TASK_BY_ID[task_id]
    claims: list[dict[str, Any]] = []
    plan = BASELINE_PLANS[task_id]

    for index, spec in enumerate(plan, start=1):
        kind = spec["kind"]
        if kind == "section":
            claim = _section_claim(
                conn,
                spec["section"],
                requirement=spec.get("requirement"),
                reason=spec.get("reason"),
                confidence=spec.get("confidence", 0.88),
                origin="model_memory",
            )
        elif kind == "mismatch":
            cited = _section(conn, spec["section"])
            source = _section(conn, spec["quote_from"])
            cited_doc = db.get_document(conn, cited.doc_id)
            assert cited_doc is not None
            claim = {
                "requirement": spec["requirement"],
                "reason": spec.get("reason", f"According to {cited_doc.title}."),
                "doc_id": cited.doc_id,
                "section_id": cited.id,
                "quote": source.text,  # deliberately from the wrong document
                "source_title": cited_doc.title,
                "requirement_key": cited.requirement_key,
                "asserted_confidence": spec.get("confidence", 0.88),
                "origin": "model_memory",
            }
        else:  # invented
            claim = {
                "requirement": spec["requirement"],
                "reason": spec["reason"],
                "doc_id": None,
                "section_id": None,
                "quote": spec.get("quote"),
                "source_title": spec.get("source_title"),
                "requirement_key": None,
                "asserted_confidence": spec.get("confidence", 0.84),
                "origin": "model_memory",
            }
        claim["id"] = f"C{index}"
        claims.append(claim)

    copy = BASELINE_COPY[task_id]
    return {
        "headline": copy["headline"],
        "summary": copy["summary"],
        "claims": claims,
        "task_title": task.title,
        "query_echo": query,
    }


def evidence_claims(
    conn: sqlite3.Connection,
    task_id: str,
    retrieval: RetrievalResult,
    *,
    max_items: int | None = None,
) -> dict[str, Any]:
    """Build a careful extraction from retrieved passages, plus one trap."""
    from .config import settings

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
