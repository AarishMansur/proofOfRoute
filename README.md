# ProofRoute

**Answers with receipts. Or no answer at all.**

ProofRoute is an evidence-first agent for synthetic government-service documents. Every requirement it shows carries a verbatim quotation, the source document, an effective date, and a verification status. When the evidence is missing, stale, unofficial, or contradictory, the agent refuses instead of guessing.

Built for the **DEV Community Sentry Agent Tracing Challenge**.

> **This is a technical demonstration using synthetic/public documents. It is not official advice.**

![ProofRoute benchmark dashboard](docs/benchmark.jpg)

The corpus is entirely fictional: the country "Atlasia", its agencies, fees, document numbers, and every URL on the reserved `.invalid` TLD do not exist. No real person or personal data is represented.

---

## What it does

ProofRoute covers four everyday government-service tasks:

| Task | Example request |
| --- | --- |
| Renew a passport | "Create a checklist for renewing my passport." |
| Apply for a student scholarship | "When is the student scholarship deadline and how much is the award?" |
| Register a small business | "Do I need a licence to sell food from my shop?" |
| Correct an identity document | "Is there a fee to correct a clerical error?" |

Every checklist item includes:

- the requirement, in plain language;
- the reason it is required;
- the source document and section;
- the exact evidence passage, copied verbatim;
- the document's effective date and revision;
- a status: `VERIFIED`, `UNSUPPORTED`, `STALE`, or `NEEDS_REVIEW`;
- the asserted model confidence next to the evidence confidence.

Refusals are not hidden. Unsupported claims move to a separate **refused** list with the failed checks visible, and an out-of-scope request produces no checklist at all.

The app also ships a deliberately ungrounded **baseline agent** that answers from model memory. Its output goes through the exact same verifier, so the comparison is controlled: the only difference is retrieval and the refusal behaviour.

---

## The evidence gate

A claim is only `VERIFIED` when all six checks pass:

1. **Source resolves** — the cited document exists in the corpus.
2. **Section belongs to that source** — the section id is real and belongs to the cited document.
3. **Quote appears verbatim** — the passage matches the source after whitespace and typographic normalisation.
4. **Claim adds no details** — every number and month in the requirement also appears in the quotation, and the passage actually supports the claim.
5. **Source is current** — the document is not superseded and is inside the 18-month freshness window.
6. **Source is primary** — official rules and notices are accepted; forums, blogs, and guidance notes are not.

| Failure | Status shown |
| --- | --- |
| Missing source, wrong section, or quote not found | `UNSUPPORTED` |
| Superseded source or outside the freshness window | `STALE` |
| Unofficial source, optional guidance, short quote, or invented detail | `NEEDS_REVIEW` |
| All six checks pass | `VERIFIED` |

In evidence-first mode, `UNSUPPORTED` claims are removed from the checklist, shown in the refused list, and emitted as a grouped Sentry warning. In baseline mode they stay visible — and are emitted as a Sentry error, because a user was shown an unsupported claim.

---
