"""Evidence verification.

The verifier is deliberately independent of how a claim was produced.  A
baseline answer and an evidence-first answer go through exactly the same
audit, which is what makes the benchmark a fair comparison.

A claim can only be VERIFIED when all of the following hold:

1. the cited document exists in the corpus,
2. the cited section exists and belongs to that document,
3. the quoted passage appears verbatim in that section,
4. the passage is specific enough and supports the claim without adding
   numbers or months the passage does not contain,
5. the source is current (not superseded, inside the freshness window),
6. the source is a primary source,
7. the claim's provenance receipt is complete and its SHA-256 evidence hash
   matches the quoted passage, the cited source, and the cited revision.

Failing 1-3 or 7 is UNSUPPORTED. Failing 5 is STALE. Failing 4 or 6 is
NEEDS_REVIEW.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta

from . import db
from .config import settings
from .retrieval import tokenize
from .types import Check, Claim, Document, ProvenanceReceipt, Section, Verdict

QUOTE_NORMALIZER = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u00a0": " ",
        "\u2026": "...",
    }
)

NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11,
    "december": 12,
}
NON_MANDATORY_PATTERNS = (
    "not an official requirement",
    "not a requirement",
    "not required",
    "not a legal requirement",
    "is not mandatory",
    "optional",
    "recommended",
    "availability varies",
)

MIN_QUOTE_CHARS = 40
MIN_SUPPORT_RATIO = 0.34
ACTION_TERMS = {
    "submit", "provide", "include", "pay", "allow", "attach", "bring", "obtain",
    "complete", "file", "sign", "write", "upload", "reserve", "verify", "report",
    "attend", "consider", "open", "publish", "ensure", "follow", "keep", "hold",
    "apply", "make", "use", "give", "add",
}


def normalize(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.translate(QUOTE_NORMALIZER)).strip().lower()


def extract_numbers(text: str) -> set[str]:
    values = set()
    for raw in NUMBER_RE.findall(text or ""):
        values.add(raw.replace(",", "").rstrip("."))
    return values


def extract_months(text: str) -> set[int]:
    lowered = (text or "").lower()
    return {number for name, number in MONTHS.items() if re.search(rf"\b{name}\b", lowered)}


def _content_tokens(text: str) -> set[str]:
    tokens: set[str] = set()
    for token in tokenize(text):
        if token in ACTION_TERMS:
            continue
        tokens.add(token)
        for part in re.split(r"[-.]", token):
            if len(part) >= 2 and part not in ACTION_TERMS:
                tokens.add(part)
    return tokens


def _support_ratio(requirement: str, quote: str) -> tuple[float, list[str], int, int]:
    claim_terms = _content_tokens(requirement)
    quote_terms = _content_tokens(quote)
    if not claim_terms:
        return 1.0, [], 0, 0
    missing = []
    matched = 0
    for term in claim_terms:
        if term in quote_terms:
            matched += 1
            continue
        if any(
            len(term) >= 4
            and len(other) >= 4
            and (term.startswith(other[:5]) or other.startswith(term[:5]))
            for other in quote_terms
        ):
            matched += 1
            continue
        missing.append(term)
    ratio = matched / len(claim_terms)
    return ratio, sorted(missing), matched, len(claim_terms)


def _parse_date(value: str) -> date | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def freshness_cutoff(as_of: date) -> date:
    # Approximate months as 30.44 days; the exact policy is documented.
    return as_of - timedelta(days=round(settings.freshness_months * 30.44))


def _resolve_section(
    conn: sqlite3.Connection, claim: Claim, doc: Document | None
) -> tuple[Section | None, str, bool]:
    """Return (section, note, quote_found_in_doc)."""
    quote = claim.quote or ""
    if claim.section_id:
        section = db.get_section(conn, claim.section_id)
        if section and doc and section.doc_id == doc.id:
            found = bool(quote) and normalize(quote) in normalize(section.text)
            return section, "The cited section belongs to the cited document.", found
        if section and doc and section.doc_id != doc.id:
            return None, (
                f"The cited section {section.id} belongs to {section.doc_id}, "
                f"not to the cited document {doc.id}."
            ), False
        if section is None and doc:
            # Fall back to locating the quote inside the cited document.
            for candidate in db.load_sections(conn, doc_ids=[doc.id]):
                if quote and normalize(quote) in normalize(candidate.text):
                    return candidate, (
                        f"Section id {claim.section_id} does not exist; the quote was found in "
                        f"section {candidate.id} of the same document."
                    ), True
            return None, f"Section id {claim.section_id} does not exist in the corpus.", False
        return None, f"Section id {claim.section_id} does not exist in the corpus.", False
    if doc and quote:
        for candidate in db.load_sections(conn, doc_ids=[doc.id]):
            if normalize(quote) in normalize(candidate.text):
                return candidate, (
                    "No section was cited; the quote was located in "
                    f"section {candidate.id} of the cited document."
                ), True
        return None, "No section was cited and the quote was not found in the document.", False
    return None, "No section or evidence passage was cited.", False


def _newer_source(
    conn: sqlite3.Connection, claim: Claim, document: Document
) -> dict | None:
    if not claim.requirement_key:
        return None
    row = conn.execute(
        """SELECT d.id, d.title, d.revision, d.effective_date, s.id AS section_id
           FROM document_sections s JOIN documents d ON d.id = s.doc_id
           WHERE s.requirement_key = ? AND d.lifecycle = 'current'
             AND d.effective_date > ? AND d.authority = 'primary'
           ORDER BY d.effective_date DESC LIMIT 1""",
        (claim.requirement_key, document.effective_date),
    ).fetchone()
    if not row:
        return None
    return {
        "doc_id": row["id"],
        "title": row["title"],
        "revision": row["revision"],
        "effective_date": row["effective_date"],
        "section_id": row["section_id"],
    }


def _source_dict(doc: Document, section: Section | None) -> dict:
    return {
        "doc_id": doc.id,
        "title": doc.title,
        "agency": doc.agency,
        "revision": doc.revision,
        "effective_date": doc.effective_date,
        "authority": doc.authority,
        "lifecycle": doc.lifecycle,
        "superseded_by": doc.superseded_by,
        "source_url": doc.source_url,
        "jurisdiction": doc.jurisdiction,
        "is_synthetic": doc.is_synthetic,
        "section_id": section.id if section else None,
        "section_heading": section.heading if section else None,
    }


def _receipt_for(claim: Claim, doc: Document | None) -> ProvenanceReceipt:
    """Return the claim's receipt, rebuilding a complete one when absent.

    Claims produced by the pipeline always carry a receipt built at
    extraction time; claims constructed directly (tests, adversarial
    benchmark cases) get one derived from the claim and resolved document.
    A receipt that was damaged in the provenance handoff is never rebuilt:
    it is validated exactly as received.
    """
    if claim.receipt is not None:
        return claim.receipt
    return ProvenanceReceipt.from_claim(claim, doc)


def _freshness_label(doc: Document | None, as_of: date) -> str:
    if doc is None:
        return "unknown"
    effective = _parse_date(doc.effective_date)
    aged = bool(effective and effective < freshness_cutoff(as_of))
    return "current" if doc.lifecycle == "current" and not aged else "stale"


def _receipt_ok(
    receipt: ProvenanceReceipt, claim: Claim, doc: Document | None
) -> tuple[bool, str]:
    missing = receipt.missing_fields()
    if missing:
        return False, "Evidence receipt is incomplete; missing " + ", ".join(missing) + "."
    if not receipt.verify_hash():
        return False, "The receipt's evidence hash does not match the evidence text."
    if receipt.evidence_text != (claim.quote or ""):
        return False, "The receipt's evidence text differs from the claim quotation (the source contents changed after extraction)."
    if receipt.section_id and claim.section_id and receipt.section_id != claim.section_id:
        return False, (
            f"The receipt cites section {receipt.section_id}, not the claimed "
            f"section {claim.section_id}."
        )
    if doc is not None:
        if receipt.source_id != doc.id:
            return False, (
                f"The receipt cites source {receipt.source_id}, but the claim "
                f"resolves to {doc.id} (correct quote, wrong source)."
            )
        if receipt.source_version and receipt.source_version != doc.revision:
            return False, (
                f"The receipt cites revision '{receipt.source_version}', but the "
                f"resolved source is '{doc.revision}'."
            )
    return True, "Evidence receipt is complete and its SHA-256 hash matches the quotation."


def _receipt_evidence(
    receipt: ProvenanceReceipt, doc: Document | None, as_of: date
) -> dict:
    data = receipt.to_dict()
    data["freshness"] = _freshness_label(doc, as_of)
    return data


def audit_claim(
    conn: sqlite3.Connection,
    claim: Claim,
    *,
    as_of: date | None = None,
) -> Verdict:
    as_of = as_of or date.today()
    checks: list[Check] = []
    quote = claim.quote or ""

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append(Check(name=name, passed=passed, detail=detail))

    doc = db.get_document(conn, claim.doc_id) if claim.doc_id else None
    receipt = _receipt_for(claim, doc)
    receipt_ok, receipt_detail = _receipt_ok(receipt, claim, doc)

    if doc is None:
        if claim.doc_id:
            detail = f"Document id {claim.doc_id} is not in the corpus."
        elif claim.source_title:
            detail = (
                f"The claim cites '{claim.source_title}', but no matching document exists in the corpus."
            )
        else:
            detail = "The claim does not cite any source document."
        check("source_resolves", False, detail)
        check("section_matches", False, "No document was resolved, so no section could be checked.")
        check("quote_verbatim", False, "There is no source passage to compare against the quote.")
        check("quote_specific", False, "No evidence passage was supplied.")
        check("quote_supports", False, "No evidence passage was supplied.")
        check("claim_adds_no_details", False, "No evidence passage was supplied.")
        check("source_current", False, "No source was resolved, so currency cannot be established.")
        check("source_authoritative", False, "No source was resolved.")
        check("receipt_complete", receipt_ok, receipt_detail)
        return Verdict(
            claim=claim,
            status="UNSUPPORTED",
            status_reason=detail + " The claim is not supported by verifiable evidence.",
            checks=checks,
            source={
                "resolved": False,
                "claimed_doc_id": claim.doc_id,
                "claimed_title": claim.source_title,
            },
            evidence={
                "quote": quote,
                "quote_found": False,
                "section_id": None,
                "section_text": None,
                "char_start": None,
                "quote_chars": len(quote),
                "receipt": _receipt_evidence(receipt, doc, as_of),
            },
            evidence_confidence=0.02,
        )

    section, section_note, quote_found = _resolve_section(conn, claim, doc)
    check("source_resolves", True, f"Resolved {doc.id}: {doc.title} ({doc.revision}).")
    check("section_matches", section is not None, section_note)
    check(
        "quote_verbatim",
        quote_found and bool(quote),
        (
            "The quoted passage appears verbatim in the cited section."
            if quote_found and quote
            else "The quoted passage does not appear in the cited source."
        ),
    )

    if section is None or not quote_found or not quote:
        reason = (
            "The quoted evidence could not be located in the cited source."
            if quote
            else "The claim supplies no evidence passage."
        )
        check("quote_specific", False, "A quotation is required before specificity can be judged.")
        check("quote_supports", False, "A quotation is required before support can be judged.")
        check("claim_adds_no_details", False, "A quotation is required before details can be compared.")
        check("source_current", doc.lifecycle == "current", f"Source lifecycle: {doc.lifecycle}.")
        check(
            "source_authoritative",
            doc.authority == "primary",
            f"Source authority: {doc.authority}.",
        )
        check("receipt_complete", receipt_ok, receipt_detail)
        return Verdict(
            claim=claim,
            status="UNSUPPORTED",
            status_reason=reason + " The agent must not present this as a requirement.",
            checks=checks,
            source=_source_dict(doc, section),
            evidence={
                "quote": quote,
                "quote_found": False,
                "section_id": section.id if section else claim.section_id,
                "section_text": section.text if section else None,
                "char_start": None,
                "quote_chars": len(quote),
                "receipt": _receipt_evidence(receipt, doc, as_of),
            },
            evidence_confidence=0.03,
        )

    haystack = normalize(section.text)
    needle = normalize(quote)
    char_start = haystack.find(needle)
    quote_long_enough = len(needle) >= MIN_QUOTE_CHARS
    check(
        "quote_specific",
        quote_long_enough,
        (
            f"The quotation is {len(needle)} characters long."
            if quote_long_enough
            else f"The quotation is only {len(needle)} characters; at least {MIN_QUOTE_CHARS} are required."
        ),
    )

    support_ratio, missing_terms, matched_terms, claim_term_count = _support_ratio(
        claim.requirement, quote
    )
    supports = support_ratio >= MIN_SUPPORT_RATIO or (
        matched_terms >= 1 and claim_term_count <= 4
    )
    check(
        "quote_supports",
        supports,
        f"{support_ratio:.0%} of the claim's distinctive terms appear in the quotation"
        + (f" (missing: {', '.join(missing_terms[:6])})." if missing_terms else "."),
    )

    claim_numbers = extract_numbers(claim.requirement)
    quote_numbers = extract_numbers(quote)
    missing_numbers = sorted(claim_numbers - quote_numbers)
    claim_months = extract_months(claim.requirement)
    quote_months = extract_months(quote)
    missing_months = sorted(claim_months - quote_months)
    no_extra_details = not missing_numbers and not missing_months
    if no_extra_details:
        detail = "Every number and month in the claim also appears in the quotation."
    else:
        pieces = []
        if missing_numbers:
            pieces.append("numbers " + ", ".join(missing_numbers))
        if missing_months:
            month_names = {v: k for k, v in MONTHS.items()}
            pieces.append("months " + ", ".join(month_names[m] for m in missing_months))
        detail = "The claim adds " + " and ".join(pieces) + " that the quotation does not contain."
    check("claim_adds_no_details", no_extra_details, detail)

    quote_lower = normalize(quote)
    non_mandatory_hits = [p for p in NON_MANDATORY_PATTERNS if p in quote_lower]
    is_mandatory = not non_mandatory_hits
    check(
        "quote_is_mandatory",
        is_mandatory,
        (
            "The passage states a requirement rather than an optional practice."
            if is_mandatory
            else "The passage describes an optional or unofficial practice: "
            + ", ".join(f"'{hit}'" for hit in non_mandatory_hits)
            + "."
        ),
    )

    effective = _parse_date(doc.effective_date)
    cutoff = freshness_cutoff(as_of)
    aged = bool(effective and effective < cutoff)
    current = doc.lifecycle == "current" and not aged
    if doc.lifecycle != "current":
        current_detail = (
            f"The source is marked '{doc.lifecycle}'"
            + (f" and was superseded by {doc.superseded_by}." if doc.superseded_by else ".")
        )
    elif aged:
        current_detail = (
            f"The source took effect on {doc.effective_date}, before the "
            f"{settings.freshness_months}-month freshness cutoff ({cutoff.isoformat()})."
        )
    else:
        current_detail = (
            f"The source is current and took effect on {doc.effective_date} "
            f"(inside the {settings.freshness_months}-month freshness window)."
        )
    check("source_current", current, current_detail)

    authoritative = doc.authority == "primary"
    check(
        "source_authoritative",
        authoritative,
        f"Source authority is '{doc.authority}'"
        + (" (a primary source)." if authoritative else "; corroborate with a primary source."),
    )
    check("receipt_complete", receipt_ok, receipt_detail)

    confidence = 0.05
    if not current:
        status = "STALE"
        status_reason = current_detail + " Do not rely on this item until it is re-verified."
        confidence = 0.35
    elif not (quote_long_enough and supports and no_extra_details and is_mandatory and authoritative):
        status = "NEEDS_REVIEW"
        problems = []
        if not quote_long_enough:
            problems.append("the quotation is too short to stand alone")
        if not supports:
            problems.append("the passage does not clearly state the claim")
        if not no_extra_details:
            problems.append("the claim adds details absent from the passage")
        if not is_mandatory:
            problems.append("the passage describes an optional practice")
        if not authoritative:
            problems.append("the source is not primary")
        status_reason = "Needs human review: " + "; ".join(problems) + "."
        confidence = 0.52
    else:
        status = "VERIFIED"
        status_reason = (
            "A current primary source contains this passage verbatim, and the passage supports "
            "the claim without adding unsupported details."
        )
        confidence = 0.97

    if not receipt_ok:
        status = "UNSUPPORTED"
        status_reason = (
            "Evidence receipt failed validation: "
            + receipt_detail
            + " The claim is blocked and must not be presented as a verified requirement."
        )
        confidence = 0.05

    newer = _newer_source(conn, claim, doc) if not current else None
    if newer:
        status_reason += (
            f" Newer source available: {newer['doc_id']} ({newer['revision']}, "
            f"effective {newer['effective_date']})."
        )

    return Verdict(
        claim=claim,
        status=status,
        status_reason=status_reason,
        checks=checks,
        source=_source_dict(doc, section),
        evidence={
            "quote": quote,
            "quote_found": True,
            "section_id": section.id,
            "section_heading": section.heading,
            "section_text": section.text,
            "char_start": char_start if char_start >= 0 else None,
            "quote_chars": len(quote),
            "normalized_match": True,
            "receipt": _receipt_evidence(receipt, doc, as_of),
        },
        evidence_confidence=confidence,
        newer_source=newer,
    )
