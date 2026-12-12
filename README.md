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

## Benchmark

The benchmark is not a scoring script over pre-baked output. It calls the same `run_agent`, the same verifier, and the same web app, then writes every case into **one Sentry trace**.

Verified local result on 11 December 2026:

| Metric | Baseline | Evidence-first |
| --- | ---: | ---: |
| Cases passed | **0 / 10** | **10 / 10** |
| Required-key coverage | **19.9%** | **100%** |
| Grounding rate (verified / claims) | **21.2%** | **70.6%** |
| Unsupported claims shown | **23** | **0** |
| Refusal accuracy | **0%** | **100%** |
| Overconfidence gap | **0.85** | **0.54** |
| Claims audited | **80** | **51** |

The full run produced **212 spans in one trace** in about **134 ms**, using the deterministic synthetic provider.

Why the baseline loses:

- it has no retrieval, so it mixes real passages with fabricated citations;
- it cites a superseded revision as current;
- it adds plausible requirements that appear nowhere in the corpus;
- it never refuses an out-of-scope request.

The evidence-first agent still surfaces difficult cases — stale revisions and non-primary guidance stay visible with warnings — but it never presents an unsupported requirement as verified.

### Reproduce it

From the web UI, open **Benchmark → Run benchmark**. Or call the API:

```bash
curl -X POST http://127.0.0.1:8000/api/benchmark
```

The latest saved run is available at `GET /api/benchmark/latest`, including the complete span list.

---
