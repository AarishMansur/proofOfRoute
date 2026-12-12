"""Small typed value objects shared by the pipeline."""

from __future__ import annotations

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
