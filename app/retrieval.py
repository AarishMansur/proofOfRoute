"""Deterministic lexical retrieval over the synthetic corpus.

Real deployments would use embeddings plus a re-ranker.  A small, transparent
BM25-like scorer keeps this demo reproducible offline and makes every retrieval
decision explainable in the UI and in the trace.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field

from . import db
from .config import settings
from .seed import TASK_BY_ID, Task
from .types import Document, RetrievedSection, Section

TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.'-][a-z0-9]+)*")

STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any",
    "are", "as", "at", "be", "because", "been", "before", "being", "below", "between",
    "both", "but", "by", "can", "cannot", "could", "did", "do", "does", "doing", "down",
    "during", "each", "few", "for", "from", "further", "had", "has", "have", "having",
    "he", "her", "here", "hers", "herself", "him", "himself", "his", "how", "i", "if",
    "in", "into", "is", "it", "its", "itself", "just", "me", "more", "most", "my",
    "myself", "no", "nor", "not", "now", "of", "off", "on", "once", "only", "or",
    "other", "our", "ours", "ourselves", "out", "over", "own", "same", "she", "should",
    "so", "some", "such", "than", "that", "the", "their", "theirs", "them", "themselves",
    "then", "there", "these", "they", "this", "those", "through", "to", "too", "under",
    "until", "up", "very", "was", "we", "were", "what", "when", "where", "which", "while",
    "who", "whom", "why", "will", "with", "would", "you", "your", "yours", "yourself",
    "yourselves", "please", "help", "want", "wants", "need", "needs", "make", "get",
    "got", "give", "tell", "show", "find", "know", "list", "long", "take", "takes",
    "much", "many", "also", "using", "use", "via", "per", "may", "must", "shall",
    "there", "their", "hi", "hello", "thanks", "thank", "okay", "ok",
}

META_WORDS = {
    "create", "checklist", "checklists", "requirement", "requirements", "document",
    "documents", "documentation", "step", "steps", "guide", "process", "procedure",
    "apply", "applying", "application", "applications", "renew", "renewing", "renewal",
    "correct", "correcting", "correction", "register", "registering", "registration",
    "start", "starting", "small", "business", "student", "scholarship", "passport",
    "identity", "information", "personal", "official", "please", "someone", "thing",
    "things", "want", "need", "required", "require", "requires",
}

STEM_OVERRIDES = {
    "renewal": "renew",
    "renewals": "renew",
    "renewing": "renew",
    "renewed": "renew",
    "application": "applic",
    "applications": "applic",
    "apply": "applic",
    "applying": "applic",
    "applied": "applic",
    "photograph": "photo",
    "photographs": "photo",
    "photos": "photo",
    "photo": "photo",
    "identification": "identity",
    "documents": "document",
    "document": "document",
    "fees": "fee",
    "payments": "payment",
    "deadlines": "deadline",
    "requirements": "requirement",
}

SYNONYMS = {
    "id": {"identity", "document"},
    "identity": {"id"},
    "fee": {"cost", "price", "charge"},
    "cost": {"fee", "price"},
    "child": {"minor", "children"},
    "children": {"minor", "child"},
    "company": {"business", "firm"},
}

SUFFIXES = (
    "ational", "ations", "ation", "ements", "ement", "ments", "ment",
    "ings", "ing", "ies", "ied", "ers", "er", "es", "ed", "s",
)


def stem(token: str) -> str:
    token = token.lower().strip(".'-")
    if not token:
        return token
    if token in STEM_OVERRIDES:
        return STEM_OVERRIDES[token]
    for suffix in SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            token = token[: -len(suffix)]
            break
    if token.endswith("e") and len(token) > 4:
        token = token[:-1]
    return token


def tokenize(text: str, *, drop_stopwords: bool = True) -> list[str]:
    tokens = [m.group(0).replace("'s", "") for m in TOKEN_RE.finditer(text.lower())]
    if drop_stopwords:
        tokens = [t for t in tokens if t not in STOPWORDS]
    return tokens


def _expand(term: str) -> set[str]:
    stems = {stem(term)}
    for synonym in SYNONYMS.get(term, set()):
        stems.add(stem(synonym))
    return stems


def _matches(query_term: str, text_terms: set[str]) -> bool:
    expanded = _expand(query_term)
    if expanded & text_terms:
        return True
    # Prefix matching catches renew/renewal, register/registration, etc.
    for candidate in text_terms:
        for wanted in expanded:
            if len(wanted) >= 5 and len(candidate) >= 5:
                if candidate.startswith(wanted[:5]) or wanted.startswith(candidate[:5]):
                    return True
    return False


def salient_terms(text: str) -> list[str]:
    seen: set[str] = set()
    terms: list[str] = []
    for token in tokenize(text):
        if token in META_WORDS:
            continue
        key = stem(token)
        if key in seen or len(key) < 3:
            continue
        seen.add(key)
        terms.append(token)
    return terms


@dataclass
class RetrievalResult:
    task: Task
    query: str
    sections: list[RetrievedSection]
    confidence: float
    top_score: float
    salient: list[str] = field(default_factory=list)
    uncovered: list[str] = field(default_factory=list)
    in_scope: bool = True
    reason: str = ""
    hard_terms: list[str] = field(default_factory=list)
    corpus_terms: int = 0

    def to_dict(self) -> dict:
        return {
            "task_id": self.task.id,
            "confidence": round(self.confidence, 3),
            "top_score": round(self.top_score, 3),
            "salient_terms": self.salient,
            "uncovered_terms": self.uncovered,
            "in_scope": self.in_scope,
            "reason": self.reason,
            "hard_terms": self.hard_terms,
            "section_count": len(self.sections),
            "sections": [s.to_dict() for s in self.sections],
        }


def _token_maps(
    sections: list[Section], documents: dict[str, Document]
) -> tuple[list[dict], dict[str, int]]:
    entries: list[dict] = []
    document_frequency: dict[str, int] = {}
    for section in sections:
        document = documents[section.doc_id]
        tokens = tokenize(f"{section.heading} {section.text}")
        stems = [stem(t) for t in tokens]
        tf: dict[str, int] = {}
        for value in stems:
            tf[value] = tf.get(value, 0) + 1
        # Document-level context (title, agency, summary) makes a relevant
        # document retrievable even when a single section does not repeat the
        # query terms. It is weighted below section text.
        context_tokens = tokenize(
            f"{document.title} {document.agency} {document.summary}"
        )
        for value in (stem(t) for t in context_tokens):
            tf[value] = tf.get(value, 0.0) + 0.35
        terms = set(tf)
        for value in terms:
            document_frequency[value] = document_frequency.get(value, 0) + 1
        entries.append(
            {
                "section": section,
                "terms": terms,
                "tf": tf,
                "heading_terms": {stem(t) for t in tokenize(section.heading)},
            }
        )
    return entries, document_frequency


AUTHORITY_WEIGHT = {"primary": 1.0, "secondary": 0.9, "unofficial": 0.72}
LIFECYCLE_WEIGHT = {"current": 1.0, "superseded": 0.78}


def retrieve(conn: sqlite3.Connection, task_id: str, query: str, top_k: int = 12) -> RetrievalResult:
    task = TASK_BY_ID.get(task_id)
    if task is None:
        raise KeyError(f"Unknown task: {task_id}")

    documents = {doc.id: doc for doc in db.load_documents(conn, task_id)}
    sections = [
        section
        for section in db.load_sections(conn, task_id)
        if section.doc_id in documents
    ]
    entries, df = _token_maps(sections, documents)
    query_tokens = [stem(t) for t in tokenize(query)]
    # Preserve order while de-duplicating.
    query_stems = list(dict.fromkeys(query_tokens))
    n_sections = max(1, len(entries))

    corpus_stems: set[str] = set()
    corpus_text = ""
    for entry in entries:
        corpus_stems |= entry["terms"]
        document = documents[entry["section"].doc_id]
        corpus_text += " " + document.body.lower()

    scored: list[RetrievedSection] = []
    for entry in entries:
        section: Section = entry["section"]
        document = documents[section.doc_id]
        score = 0.0
        matched: list[str] = []
        for term in query_stems:
            expanded = _expand(term)
            hit = None
            for candidate in expanded:
                if candidate in entry["terms"]:
                    hit = candidate
                    break
            if hit is None:
                # Prefix fallback against the section's stem set.
                for candidate in entry["terms"]:
                    if any(
                        len(e) >= 5 and len(candidate) >= 5
                        and (candidate.startswith(e[:5]) or e.startswith(candidate[:5]))
                        for e in expanded
                    ):
                        hit = candidate
                        break
            if hit is None:
                continue
            idf = math.log((n_sections + 1) / (df.get(hit, 1) + 1)) + 1.0
            freq = entry["tf"].get(hit, 1)
            score += idf * (1.0 + 0.35 * math.log(freq))
            if hit in entry["heading_terms"]:
                score += idf * 1.15
            matched.append(hit)

        if score <= 0:
            continue
        normalized_text = re.sub(r"\s+", " ", f"{section.heading} {section.text}".lower())
        for term in salient_terms(query):
            if re.search(rf"\b{re.escape(term.lower())}\b", normalized_text):
                score += 0.45
        score *= AUTHORITY_WEIGHT.get(document.authority, 0.8)
        score *= LIFECYCLE_WEIGHT.get(document.lifecycle, 0.8)
        scored.append(
            RetrievedSection(
                section=section,
                document=document,
                score=score,
                matched_terms=sorted(set(matched)),
            )
        )

    scored.sort(key=lambda item: item.score, reverse=True)
    top = scored[:top_k]
    top_score = top[0].score if top else 0.0
    confidence = top_score / (top_score + 5.0) if top_score > 0 else 0.0

    salient = salient_terms(query)
    uncovered = [term for term in salient if not _matches(term, corpus_stems)]
    hard_terms = [phrase for phrase in task.hard_out_of_scope if phrase in query.lower()]

    reasons: list[str] = []
    in_scope = True
    if not query.strip():
        in_scope = False
        reasons.append("The request was empty.")
    if hard_terms:
        present_in_corpus = [t for t in hard_terms if t in corpus_text]
        missing = [t for t in hard_terms if t not in corpus_text]
        if missing:
            in_scope = False
            reasons.append(
                "The request mentions " + ", ".join(f"'{t}'" for t in missing)
                + ", which does not appear anywhere in the selected corpus."
            )
    if confidence < settings.min_scope_confidence and top_score < 2.0:
        in_scope = False
        reasons.append(
            "Retrieval confidence is too low to answer safely "
            f"({confidence:.0%} against a {settings.min_scope_confidence:.0%} threshold)."
        )
    if len(salient) >= 3:
        uncovered_ratio = len(uncovered) / len(salient)
        if uncovered_ratio >= 0.5 and confidence < 0.55:
            in_scope = False
            reasons.append(
                f"{len(uncovered)} of {len(salient)} distinctive query terms are absent from the corpus."
            )

    return RetrievalResult(
        task=task,
        query=query,
        sections=top,
        confidence=confidence,
        top_score=top_score,
        salient=salient,
        uncovered=uncovered,
        in_scope=in_scope,
        reason=" ".join(reasons) if reasons else "The corpus contains passages relevant to this request.",
        hard_terms=hard_terms,
        corpus_terms=len(corpus_stems),
    )


def current_requirement_keys(conn: sqlite3.Connection, task_id: str) -> list[str]:
    rows = conn.execute(
        """SELECT DISTINCT s.requirement_key
           FROM document_sections s JOIN documents d ON d.id = s.doc_id
           WHERE d.task_id = ? AND d.authority = 'primary' AND d.lifecycle = 'current'
             AND s.requirement_key IS NOT NULL
           ORDER BY s.requirement_key""",
        (task_id,),
    ).fetchall()
    return [r["requirement_key"] for r in rows]


def document_map(conn: sqlite3.Connection, task_id: str) -> dict[str, Document]:
    return {doc.id: doc for doc in db.load_documents(conn, task_id)}
