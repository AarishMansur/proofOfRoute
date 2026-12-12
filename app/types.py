"""Small typed value objects shared by the pipeline."""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class Document:
    id: str
    task_id: str
    title: str
    agency: str
    doc_type: str
    jurisdiction: str
    effective_date: str
    revision: str
    source_url: str
    authority: str
    lifecycle: str
    superseded_by: str | None
    is_synthetic: bool
    summary: str
    body: str
    checksum: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Section:
    id: str
    doc_id: str
    ordinal: int
    heading: str
    text: str
    requirement_key: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RetrievedSection:
    section: Section
    document: Document
    score: float
    matched_terms: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        # Deliberately does not include document.body: traces and API payloads
        # should not carry the whole corpus on every retrieval.
        return {
            "section_id": self.section.id,
            "doc_id": self.document.id,
            "title": self.document.title,
            "agency": self.document.agency,
            "revision": self.document.revision,
            "effective_date": self.document.effective_date,
            "authority": self.document.authority,
            "lifecycle": self.document.lifecycle,
            "heading": self.section.heading,
            "requirement_key": self.section.requirement_key,
            "score": round(self.score, 4),
            "matched_terms": self.matched_terms,
        }


@dataclass
class ProvenanceReceipt:
    """The typed evidence receipt attached to every claim.

    A claim is only as trustworthy as its receipt: source, revision, section,
    the exact evidence text, the SHA-256 hash of that text, and the date the
    source took effect.  The verifier recomputes the hash itself; a receipt
    whose fields are missing or whose hash does not match the evidence text
    can never support a VERIFIED claim.
    """

    claim_id: str = ""
    source_id: str = ""
    source_version: str = ""
    section_id: str = ""
    evidence_text: str = ""
    evidence_hash: str = ""
    effective_date: str = ""
    requirement_key: str | None = None

    REQUIRED_FIELDS = (
        "claim_id",
        "source_id",
        "source_version",
        "section_id",
        "evidence_text",
        "evidence_hash",
        "effective_date",
    )

    def missing_fields(self) -> list[str]:
        """Return the required fields that are empty."""
        return [
            name
            for name in self.REQUIRED_FIELDS
            if not str(getattr(self, name) or "").strip()
        ]

    def validate_complete(self) -> list[str]:
        """Return required fields that are missing."""
        return self.missing_fields()

    @property
    def complete(self) -> bool:
        return not self.missing_fields()

    def compute_hash(self, text: str | None = None) -> str:
        """Compute the deterministic SHA-256 hash of the evidence text."""
        payload = self.evidence_text if text is None else text
        return "sha256:" + hashlib.sha256((payload or "").encode("utf-8")).hexdigest()

    def verify_hash(self) -> bool:
        """Return whether evidence_hash matches evidence_text."""
        if not self.evidence_hash or not self.evidence_text:
            return False
        return self.evidence_hash == self.compute_hash()

    @classmethod
    def from_claim(cls, claim: Any, document: Any = None) -> "ProvenanceReceipt":
        evidence_text = claim.quote or ""
        return cls(
            claim_id=claim.id or "",
            source_id=claim.doc_id or "",
            source_version=(document.revision if document is not None else ""),
            section_id=claim.section_id or "",
            evidence_text=evidence_text,
            evidence_hash=(
                "sha256:" + hashlib.sha256(evidence_text.encode("utf-8")).hexdigest()
                if evidence_text
                else ""
            ),
            effective_date=(document.effective_date if document is not None else ""),
            requirement_key=claim.requirement_key,
        )

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["complete"] = self.complete
        data["missing_fields"] = self.missing_fields()
        data["hash_matches"] = self.verify_hash()
        data["recomputed_hash"] = self.compute_hash() if self.evidence_text else ""
        return data


@dataclass
class Claim:
    id: str
    requirement: str
    reason: str
    asserted_confidence: float
    doc_id: str | None = None
    section_id: str | None = None
    quote: str | None = None
    source_title: str | None = None
    requirement_key: str | None = None
    origin: str = "model"
    provenance_note: str | None = None
    receipt: ProvenanceReceipt | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Check:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Verdict:
    claim: Claim
    status: str
    status_reason: str
    checks: list[Check]
    source: dict[str, Any] | None
    evidence: dict[str, Any]
    evidence_confidence: float
    newer_source: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim": self.claim.to_dict(),
            "status": self.status,
            "status_reason": self.status_reason,
            "checks": [c.to_dict() for c in self.checks],
            "source": self.source,
            "evidence": self.evidence,
            "evidence_confidence": round(self.evidence_confidence, 3),
            "asserted_confidence": round(self.claim.asserted_confidence, 3),
            "confidence_gap": round(
                self.claim.asserted_confidence - self.evidence_confidence, 3
            ),
            "newer_source": self.newer_source,
        }


STATUS_MEANING = {
    "VERIFIED": "A current, authoritative passage supports this requirement verbatim.",
    "UNSUPPORTED": "No resolvable source and verbatim passage support this requirement.",
    "STALE": "The cited passage exists, but the source is superseded or outside the freshness window.",
    "NEEDS_REVIEW": "The passage exists but is weak, unofficial, ambiguous, or adds details it does not contain.",
}
