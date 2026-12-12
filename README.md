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

The app also ships a deliberately lossy **baseline agent**. It runs the same planner, retrieval, and extractor as the evidence-first agent, but its internal handoff keeps the display text and silently drops the document id, section id, verbatim quote, and requirement key. Its output goes through the exact same verifier, so the comparison isolates one variable: provenance loss.

---

## One shared pipeline, one lossy handoff

Both agents run the same seven stages:

```
request → planner → source retrieval → claim extraction
        → provenance handoff → verifier → finalizer
```

The planner and extractor are model calls (or the deterministic synthetic provider). Retrieval, the handoff, the verifier, and the finalizer are ordinary code. The only intentional difference is the handoff:

| Stage | Baseline | Evidence-first |
| --- | --- | --- |
| Planner | same plan and requirement keys | same plan and requirement keys |
| Source retrieval | same corpus search | same corpus search |
| Claim extraction | same extractor output | same extractor output |
| **Provenance handoff** | **display packet: requirement and source title only; drops `doc_id`, `section_id`, `quote`, `requirement_key`** | **lossless round-trip of the full structured claim** |
| Verifier | same seven checks | same seven checks |
| Finalizer | shows every audited item, including unsupported ones | presents verified items, refuses unsupported ones |

The baseline finalizer can still resolve a source title to a document id, so the checklist looks sourced. It cannot recover the section id or the verbatim quote, so the shared verifier has nothing to confirm. That is the bug the trace is built to expose: the evidence was retrieved, but it did not survive the handoff.

---

## The evidence gate

A claim is only `VERIFIED` when all seven checks pass:

1. **Source resolves** — the cited document exists in the corpus.
2. **Section belongs to that source** — the section id is real and belongs to the cited document.
3. **Quote appears verbatim** — the passage matches the source after whitespace and typographic normalisation.
4. **Claim adds no details** — every number and month in the requirement also appears in the quotation, and the passage actually supports the claim.
5. **Source is current** — the document is not superseded and is inside the 18-month freshness window.
6. **Source is primary** — official rules and notices are accepted; forums, blogs, and guidance notes are not.
7. **Provenance receipt is complete** — the typed receipt (`ProvenanceReceipt`) carries source id, revision, section id, evidence text, SHA-256 evidence hash, and effective date; the verifier recomputes the hash and checks it against the claim.

| Failure | Status shown |
| --- | --- |
| Missing source, wrong section, or quote not found | `UNSUPPORTED` |
| Superseded source or outside the freshness window | `STALE` |
| Unofficial source, optional guidance, short quote, or invented detail | `NEEDS_REVIEW` |
| All seven checks pass | `VERIFIED` |

In evidence-first mode, `UNSUPPORTED` claims are removed from the checklist, shown in the refused list, and emitted as a grouped Sentry warning. In baseline mode they stay visible — and are emitted as a Sentry error, because a user was shown an unsupported claim.

---

## Benchmark

The benchmark is not a scoring script over pre-baked output. It calls the same `run_agent` — same planner, retrieval, extractor, handoff, and verifier — and the same web app, then writes every case into **one Sentry trace**.

Verified local result on 12 December 2026:

| Metric | Baseline | Evidence-first |
| --- | ---: | ---: |
| Cases passed | **5 / 10** | **10 / 10** |
| Required-key coverage | **0.0%** | **100%** |
| Grounding rate (verified / claims) | **0.0%** | **70.6%** |
| Unsupported claims shown | **51** | **0** |
| Refusal accuracy | **100%** | **100%** |
| Overconfidence gap | **0.79** | **0.54** |
| Claims audited | **51** | **51** |
| Passages retrieved | **148** | **148** |
| Claims extracted | **51** | **51** |
| Provenance preserved / lost | **0 / 46** | **46 / 0** |

The full run produced **243 spans in one trace**, using the deterministic synthetic provider.

Both agents retrieve the same 148 passages and extract the same 51 candidate claims, so the difference is not retrieval quality or generation quality. The baseline handoff preserves provenance for 0 of the 46 source-backed claims; the evidence-first handoff preserves all 46. The five baseline passes are the five refusal cases: it refuses the same out-of-scope requests, but every in-scope checklist it presents is unverifiable.

Why the baseline loses:

- its handoff drops the section id and verbatim quote the verifier needs;
- the finalizer resolves source titles but cannot recover the evidence behind them;
- every in-scope baseline claim is therefore `UNSUPPORTED`, while the checklist still looks complete;
- the five baseline passes are only the refusal cases.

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
pytest -q                      # 60 tests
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
| `PROOFROUTE_USER_ID` | `proofroute-demo-user` | Opaque user id shown in Sentry Conversations (per-request `user_id` overrides it). |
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

Sentry is the system of record for what the agent did. The app uses the Sentry Python SDK directly (`sentry_sdk.start_span`) rather than auto-instrumentation, so the spans describe the agent's real decisions. The model client talks to any OpenAI-compatible endpoint over `httpx`, so the SDK's OpenAI auto-integration does not apply; the manual `gen_ai.*` spans are the single AI-span producer.

Sentry is initialised with `data_collection={"gen_ai": {"inputs": ..., "outputs": ...}}` (driven by `PROOFROUTE_TRACE_CONTENT`). Every run also gets a `gen_ai.conversation.id` and a `set_user` identity, so runs appear in **Explore → Agents → Conversations** and can be filtered by user. `POST /api/runs` and `/api/compare` accept optional `conversation_id` and `user_id` fields to reuse a chat session or attribute a request.

Set `SENTRY_DSN` in `.env`, restart the app, and run a checklist. The UI pill changes from **Local mirror only** to **Sentry connected**. To send one trace from the command line and print its Sentry URL:

```bash
python scripts/verify_sentry_agent.py --mode evidence_first
```

### Span tree

```
gen_ai.invoke_agent              invoke_agent ProofRoute Evidence Agent   (root)
├─ gen_ai.chat                   chat proofroute-synthetic-planner
├─ gen_ai.execute_tool           execute_tool search_synthetic_corpus
├─ gen_ai.execute_tool           execute_tool check_request_scope
├─ gen_ai.chat                   chat proofroute-synthetic-extractor
├─ gen_ai.execute_tool           execute_tool handoff_provenance
├─ gen_ai.execute_tool           execute_tool audit_claims
│  ├─ gen_ai.execute_tool        execute_tool verify_claim_evidence  C1
│  ├─ gen_ai.execute_tool        execute_tool verify_claim_evidence  C2
│  └─ … one span per audited claim
├─ gen_ai.execute_tool           execute_tool finalize_answer
└─ (root attributes)             counts, grounding, coverage, confidence, handoff mode
```

A refusal trace stops early: the scope-guard span records why, the root span gets `proofroute.answer.refused=true`, and no extraction, handoff, or claim spans are created.

The baseline and evidence-first traces have the same shape except for one span. `execute_tool handoff_provenance` is an error in the baseline trace, with `proofroute.handoff.fields_dropped` listing the four lost fields; in the evidence-first trace it completes normally with `provenance_preserved=46` and no dropped fields. That contrast is the point of the demo.

### Attributes that make the trace useful

| Attribute | Meaning |
| --- | --- |
| `gen_ai.operation.name` | `invoke_agent`, `execute_tool`, or `chat`. |
| `gen_ai.agent.name` | Evidence Agent, Baseline Agent, Comparison, or Benchmark. |
| `gen_ai.request.model` / `gen_ai.provider.name` | Model and provider actually used. |
| `gen_ai.tool.name` | Retrieval, scope guard, handoff, verifier, or finalizer. |
| `gen_ai.usage.input_tokens` / `output_tokens` | Token usage per chat span and run total. |
| `gen_ai.input.messages` / `gen_ai.output.messages` | Optional content capture (`PROOFROUTE_TRACE_CONTENT`). |
| `proofroute.mode` | `evidence_first`, `baseline`, `compare`, or `benchmark`. |
| `proofroute.pipeline.shared` / `proofroute.pipeline.stages` | Confirms both agents ran the same pipeline. |
| `proofroute.handoff.mode` | `provenance_preserved` or `lossy_display_packet`. |
| `proofroute.handoff.provenance_preserved` / `provenance_lost` | Claims whose structured evidence survived or was dropped. |
| `proofroute.handoff.fields_dropped` | The fields the baseline handoff silently lost. |
| `proofroute.extraction.claims` / `with_provenance` | Extractor output before the handoff. |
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
- **Baseline provenance loss** → warning issue grouped by task, with the dropped fields attached; the handoff span is also marked as an error.
- **Out-of-scope refusal** → warning with the retrieval reason and uncovered terms.
- **Benchmark regression** → error if evidence-first drops below 90% pass rate, misses a refusal, or presents an unsupported claim.

Sentry metrics emitted by the pipeline:

- `proofroute.claims` (count by status, mode, task)
- `proofroute.grounding_rate` and `proofroute.overconfidence_gap` (distributions)
- `proofroute.refusals` (count by reason)
- `proofroute.run_duration` (distribution)
- `proofroute.benchmark.pass_rate`, `proofroute.benchmark.coverage`,
  `proofroute.benchmark.presented_unsupported`,
  `proofroute.benchmark.provenance_preserved_baseline`, and
  `proofroute.benchmark.provenance_preserved_evidence`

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
agent.run_agent  (one shared pipeline)
        ├─ planner
        ├─ source retrieval
        ├─ claim extraction
        ├─ provenance handoff
        │    ├─ evidence_first: lossless structured provenance
        │    └─ baseline: lossy display packet (drops doc_id, section_id, quote, requirement_key)
        ├─ verifier (same seven checks, one span per claim)
        └─ finalizer (present or refuse, by mode)
        │
        ▼
telemetry.py ── Sentry spans, issues, metrics
        └──────── local SQLite mirror ── UI waterfall
```

### Key files

| Path | Responsibility |
| --- | --- |
| `app/main.py` | FastAPI routes, PII guard, security headers, static app. |
| `app/agent.py` | Shared pipeline, planner, lossy and lossless handoffs, verifier call, finalizer, refusal handling, coverage, confidence. |
| `app/retrieval.py` | Deterministic BM25-like retrieval and scope guard. |
| `app/verifier.py` | The seven evidence checks and the four-status taxonomy. |
| `app/synthetic.py` | Deterministic planner and extractor stand-ins used by both agents. |
| `app/llm.py` | OpenAI-compatible client with synthetic fallback. |
| `app/telemetry.py` | Sentry spans, metrics, grouped issues, local mirror. |
| `app/benchmark.py` | Ten-case benchmark inside one trace, with retrieval and provenance aggregates. |
| `app/seed.py` | Fictional Atlasia corpus and benchmark cases. |
| `app/db.py` | SQLite schema, run persistence, trace hydration. |
| `app/static/` | Single-page interface, waterfall, document viewer. |
| `tests/` | 60 tests over retrieval, verification, PII, agents, benchmark, API. |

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

The response contains the checklist, refused items, counts, coverage, confidence, provenance, `trace_id`, and the full span list. `/api/runs` and `/api/compare` also accept optional `conversation_id` (opaque, `[A-Za-z0-9_-]+`) and `user_id` fields for Sentry Conversations grouping and user attribution.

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
- evidence-first and baseline counts, shared retrieval and extraction, lossy vs lossless handoff, trace span taxonomy, unique trace ids, and whole-run refusal;
- the benchmark quality bar and 243-span trace;
- API smoke tests, security headers, run history, trace lookup, and benchmark persistence.

---

## Limitations

- Retrieval is transparent lexical scoring, not embeddings; it is tuned for this small corpus.
- The synthetic provider is a deterministic simulation of a planner and an extractor, not a real LLM. Set `LLM_PROVIDER=openai` to use a real endpoint; the pipeline and the verifier do not change.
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
