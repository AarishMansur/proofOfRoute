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

## Quick start

Requires **Python 3.11+** (tested on 3.14.5). No API key is needed: the default provider is deterministic and offline.

```bash
python -m venv .venv
```

Windows:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python seed_data.py
uvicorn app.main:app --reload
```

macOS / Linux:

```bash
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python seed_data.py
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>.

The first run creates `data/proofroute.db`, loads 12 synthetic documents, 61 sections, and 10 benchmark cases.

Useful commands:

```bash
python seed_data.py            # idempotent; skips existing data
python seed_data.py --reset    # wipe corpus, runs, and trace mirror
pytest -q                      # 56 tests
python -m compileall app       # byte-compile check
```

---

## Configuration

All settings have safe defaults. Copy `.env.example` to `.env` only when you want to override something.

| Variable | Default | Purpose |
| --- | --- | --- |
| `SENTRY_DSN` | empty | Enables Sentry tracing and issues. Without it the local trace mirror is used. |
| `SENTRY_ENVIRONMENT` | `development` | Sentry environment tag. |
| `SENTRY_RELEASE` | `proofroute@1.0.0` | Sentry release tag. |
| `SENTRY_TRACES_SAMPLE_RATE` | `1.0` | Trace sampling rate. |
| `SENTRY_TRACE_URL_TEMPLATE` | sentry.io trace URL | Used for "Open in Sentry" links. |
| `SENTRY_SEND_DEFAULT_PII` | `false` | Must stay off for this demo. |
| `LLM_PROVIDER` | `auto` | `auto`, `synthetic`, or `openai`. |
| `OPENAI_API_KEY` | empty | When set with `auto`, the OpenAI-compatible provider is used. |
| `OPENAI_BASE_URL` | `https://api.openai.com/v1` | Any OpenAI-compatible `/chat/completions` endpoint. |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model name sent to the endpoint. |
| `LLM_TIMEOUT_SECONDS` | `45` | Provider request timeout. |
| `PROOFROUTE_DB` | `./data/proofroute.db` | SQLite path for corpus and trace mirror. |
| `PROOFROUTE_FRESHNESS_MONTHS` | `18` | Evidence freshness window. |
| `PROOFROUTE_MIN_SCOPE_CONFIDENCE` | `0.28` | Retrieval confidence needed to answer. |
| `PROOFROUTE_MAX_CHECKLIST_ITEMS` | `12` | Maximum claims audited per run. |
| `PROOFROUTE_TRACE_CONTENT` | `true` | Include prompts/responses as `gen_ai` attributes. |

The OpenAI-compatible client is intentionally small: one `POST /chat/completions` call, JSON output validation, one retry, then a fallback to the deterministic provider. If the model call fails, the run is still completed and the fallback is labelled in the trace.

---

## Sentry Agent Tracing

Sentry is the system of record for what the agent did. The app uses the Sentry Python SDK directly (`sentry_sdk.start_span`) rather than auto-instrumentation, so the spans describe the agent's real decisions.

Set `SENTRY_DSN` in `.env`, restart the app, and run a checklist. The UI pill changes from **Local mirror only** to **Sentry connected**.

### Span tree

```
gen_ai.invoke_agent              invoke_agent ProofRoute Evidence Agent   (root)
├─ gen_ai.execute_tool           execute_tool search_synthetic_corpus
├─ gen_ai.execute_tool           execute_tool check_request_scope
├─ gen_ai.chat                   chat proofroute-synthetic-v1
├─ gen_ai.execute_tool           execute_tool audit_claims
│  ├─ gen_ai.execute_tool        execute_tool verify_claim_evidence  C1
│  ├─ gen_ai.execute_tool        execute_tool verify_claim_evidence  C2
│  └─ … one span per audited claim
└─ (root attributes)             counts, grounding, coverage, confidence
```

A refusal trace stops early: the scope-guard span records why, the root span gets `proofroute.answer.refused=true`, and no model call or claim spans are created.

### Attributes that make the trace useful

| Attribute | Meaning |
| --- | --- |
| `gen_ai.operation.name` | `invoke_agent`, `execute_tool`, or `chat`. |
| `gen_ai.agent.name` | Evidence Agent, Baseline Agent, Comparison, or Benchmark. |
| `gen_ai.request.model` / `gen_ai.provider.name` | Model and provider actually used. |
| `gen_ai.tool.name` | Retrieval, scope guard, or verifier. |
| `gen_ai.usage.input_tokens` / `output_tokens` | Token usage per chat span and run total. |
| `gen_ai.input.messages` / `gen_ai.output.messages` | Optional content capture (`PROOFROUTE_TRACE_CONTENT`). |
| `proofroute.mode` | `evidence_first`, `baseline`, `compare`, or `benchmark`. |
| `proofroute.claim.id` | Claim identifier, e.g. `C4`. |
| `proofroute.claim.status` | `VERIFIED`, `UNSUPPORTED`, `STALE`, or `NEEDS_REVIEW`. |
| `proofroute.checks.failed` | Names of the evidence checks that failed. |
| `proofroute.claim.confidence_gap` | Asserted confidence minus evidence confidence. |
| `proofroute.retrieval.confidence` | Retrieval confidence before answering. |
| `proofroute.grounding.rate` | Verified claims divided by audited claims. |
| `proofroute.coverage.rate` | Required keys covered by verified items. |
| `proofroute.benchmark.case_id` | Case span grouping in the benchmark trace. |

Useful Sentry searches:

```text
proofroute.claim.status:UNSUPPORTED
proofroute.mode:baseline
proofroute.scope.in_scope:false
proofroute.benchmark.case_id:case-passport-embassy
```

### Issues and metrics

Verification failures are not only span attributes:

- **Baseline unsupported claim** → error issue, fingerprint grouped per task.
- **Evidence-first guardrail block** → warning issue, same grouping but a different fingerprint.
- **Out-of-scope refusal** → warning with the retrieval reason and uncovered terms.
- **Benchmark regression** → error if evidence-first drops below 90% pass rate, misses a refusal, or presents an unsupported claim.

Sentry metrics emitted by the pipeline:

- `proofroute.claims` (count by status, mode, task)
- `proofroute.grounding_rate` and `proofroute.overconfidence_gap` (distributions)
- `proofroute.refusals` (count by reason)
- `proofroute.run_duration` (distribution)
- `proofroute.benchmark.pass_rate`, `proofroute.benchmark.coverage`,
  `proofroute.benchmark.presented_unsupported`

### The local trace mirror

When `SENTRY_DSN` is empty, ProofRoute still records every span to SQLite and renders the same waterfall in the UI. The interface labels this **local mirror** and says Sentry is the system of record. This keeps the demo inspectable offline; it is not a replacement for Sentry.

Each run stores its own trace id and span tree. Open a span in the UI to see timing, status, attributes, and raw JSON.

---

## Architecture

```
Browser (HTML/CSS/JS)
        │
        ▼
FastAPI app/main.py ── PII guard ── SQLite corpus
        │
        ▼
agent.run_agent
        ├─ evidence_first
        │    retrieval tool → scope guard → model extraction
        │    → one verifier span per claim → checklist + refusals
        └─ baseline
             model memory → same verifier → checklist
        │
        ▼
telemetry.py ── Sentry spans, issues, metrics
        └──────── local SQLite mirror ── UI waterfall
```

### Key files

| Path | Responsibility |
| --- | --- |
| `app/main.py` | FastAPI routes, PII guard, security headers, static app. |
| `app/agent.py` | Both agent paths, refusal handling, coverage, confidence, summary. |
| `app/retrieval.py` | Deterministic BM25-like retrieval and scope guard. |
| `app/verifier.py` | The six evidence checks and the four-status taxonomy. |
| `app/synthetic.py` | Deterministic stand-in that simulates baseline and extractor behaviour. |
| `app/llm.py` | OpenAI-compatible client with synthetic fallback. |
| `app/telemetry.py` | Sentry spans, metrics, grouped issues, local mirror. |
| `app/benchmark.py` | Ten-case benchmark inside one trace. |
| `app/seed.py` | Fictional Atlasia corpus and benchmark cases. |
| `app/db.py` | SQLite schema, run persistence, trace hydration. |
| `app/static/` | Single-page interface, waterfall, document viewer. |
| `tests/` | 56 tests over retrieval, verification, PII, agents, benchmark, API. |

---

## Synthetic corpus

- 12 documents, 61 sections, 8 current documents.
- Four tasks, three documents per task.
- Every document starts with `[SYNTHETIC DEMONSTRATION DOCUMENT - NOT OFFICIAL ADVICE]`.
- Every URL uses `https://demo.invalid/...`.
- The corpus deliberately includes:
  - current primary rules that support `VERIFIED` items;
  - superseded revisions that produce `STALE` items;
  - forums, blogs, and guidance notes that produce `NEEDS_REVIEW` items;
  - plausible requirements with no source, which the agent refuses.

A sample passport run audits 11 candidates and produces 8 verified, 1 stale, 1 needs-review, and 1 refused claim, covering all 8 required keys.

---

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | Corpus and seed status. |
| `GET` | `/api/config` | Provider, Sentry status, policy, corpus stats. |
| `GET` | `/api/tasks` | Task cards with document and requirement counts. |
| `GET` | `/api/documents` | Document list; optional `?task_id=`. |
| `GET` | `/api/documents/{doc_id}` | Full document and sections. |
| `GET` | `/api/scope-check` | Explain whether the corpus covers a request, without a model call. |
| `POST` | `/api/runs` | Run one agent mode. |
| `POST` | `/api/compare` | Run baseline and evidence-first inside one trace. |
| `GET` | `/api/runs` | Recent runs. |
| `GET` | `/api/runs/{run_id}` | One run with answer and spans. |
| `GET` | `/api/traces/{trace_id}` | Every run and span for a trace. |
| `POST` | `/api/benchmark` | Run the ten-case benchmark. |
| `GET` | `/api/benchmark/latest` | Latest benchmark run. |
| `GET` | `/api/diagnostics` | Runtime self-check. |

Example:

```bash
curl -X POST http://127.0.0.1:8000/api/runs \
  -H "Content-Type: application/json" \
  -d '{
    "query": "Create a checklist for renewing my passport.",
    "task_id": "passport_renewal",
    "mode": "evidence_first"
  }'
```

The response contains the checklist, refused items, counts, coverage, confidence, provenance, `trace_id`, and the full span list.

---

## Privacy and safety

- **PII is blocked before the model sees it.** The API rejects emails, phone numbers, social security numbers, identity-document numbers, and dates of birth with a `422` and a generic explanation.
- **No personal data collection.** The UI never asks for names, addresses, or document numbers.
- **No real documents or secrets.** The corpus is fictional, and every URL is on `.invalid`.
- **No PII in traces by default.** `SENTRY_SEND_DEFAULT_PII=false`; prompts and responses can be disabled entirely with `PROOFROUTE_TRACE_CONTENT=false`.
- **Visible disclaimer.** The synthetic-document notice is in the page, the API config, every answer's policy block, and this README.
- **Refusals are visible.** The agent never silently drops a failed claim; unsupported items are listed with their failed checks.

The PII guard is a demo-grade regex layer, not a complete DLP product. A production system would add a classifier, document ingestion controls, retention limits, and human review.

---

## Tests

```bash
pytest -q
```

The suite uses a throwaway SQLite database and the deterministic provider, so it does not touch `data/proofroute.db` or require network access. It covers:

- all four verifier statuses plus section mismatch, missing document, short quote, added numbers, and optional guidance;
- retrieval scope guard, refusal paths, and required-key coverage for every task;
- PII detection and false-positive handling (including ISO dates);
- evidence-first and baseline counts, trace span taxonomy, unique trace ids, and whole-run refusal;
- the benchmark quality bar and 212-span trace;
- API smoke tests, security headers, run history, trace lookup, and benchmark persistence.

---

## Limitations

- Retrieval is transparent lexical scoring, not embeddings; it is tuned for this small corpus.
- The synthetic provider is a deterministic simulation of two model behaviours, not a real LLM. Set `LLM_PROVIDER=openai` to use a real endpoint; the verifier does not change.
- SQLite and the local trace mirror are for demonstration. Use Sentry as the observability backend and a real database for production.
- The 18-month freshness window and `0.28` scope threshold are policy choices, not universal truths.
- This is not legal, immigration, tax, or government advice.

---

## Screenshots

Benchmark view:

![Benchmark comparison](docs/benchmark.jpg)

Evidence-first checklist with a visible refusal:

![Evidence-first checklist](docs/checklist.jpg)

---

*ProofRoute is a technical demonstration. All documents, agencies, fees, and URLs are fictional.*
