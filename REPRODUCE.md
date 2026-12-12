# Reproduce ProofRoute

ProofRoute is an evidence-first checklist agent over a fictional Atlasia
document corpus. The headline experiment is a silent provenance failure:

- **Before** (`proofroute@before`): retrieval and extraction succeed, then the
  internal provenance handoff drops the evidence hash. The finalizer still
  produces a polished checklist that nobody can audit.
- **After** (`proofroute@after`): the same handoff preserves a typed
  provenance receipt per claim, and the verifier recomputes its SHA-256 hash.
  Claims with incomplete receipts are blocked and shown as refusals.

This is a technical demonstration using synthetic documents. It is not
official advice.

## Prerequisites

- Python 3.11+
- No network access is required for the deterministic offline mode.

## Installation

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # optional; defaults already run offline
```

## Seed the corpus

```bash
LLM_PROVIDER=synthetic python seed_data.py --reset
```

(On Windows PowerShell use `$env:LLM_PROVIDER = "synthetic"` first, or set
`LLM_PROVIDER=synthetic` in `.env`.)

This creates/resets the local SQLite database with the fictional Atlasia
documents (including superseded revisions such as `DOC-PPT-011-R1`, replaced
by `DOC-PPT-011-R3`).

## Tests

```bash
pytest -q
```

`pytest.ini` sets `pythonpath = .`, so no `PYTHONPATH` is needed. Both
`pytest -q` and `PYTHONPATH=. pytest -q` pass.

## Benchmark (query cases + adversarial receipt cases)

```bash
LLM_PROVIDER=synthetic python -m app.benchmark
```

This runs the labeled query benchmark for both versions and writes generated
reports (never hand-edited numbers):

- `reports/benchmark-before.json`
- `reports/benchmark-after.json`
- `reports/comparison.json`

The reports include per-mode metrics (claims, verified/unsupported/stale/
needs-review counts, provenance losses and completeness, incomplete receipts
accepted, refusal accuracy, median latency, tokens, estimated cost, model and
tool calls) and 16 adversarial receipt cases (missing source id/hash, wrong
hash, wrong section, wrong source version, stale/superseded source, optional
guidance as mandatory, wrong service document, correct quote with wrong
source, contents changed after extraction, invented number, out-of-scope).

## Run the web app

```bash
LLM_PROVIDER=synthetic uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000 and select a task, then:

- **Before · reproduce the bug** — run the passport renewal checklist. Every
  item is shown as UNSUPPORTED with a `claim provenance lost` note; the
  banner reads `UNVERIFIABLE CHECKLIST PRODUCED`.
- **After · enforce provenance** — the same query yields verified items with
  visible claim receipts (source id, revision, section, evidence hash,
  recomputed hash, freshness) and blocked claims under "Refused by the
  evidence gate".
- **Compare both** — side-by-side checklists plus a stage table
  (retrieval → extraction → handoff → verification → finalization → result).

API equivalents:

```bash
curl http://127.0.0.1:8000/healthz

curl -X POST http://127.0.0.1:8000/api/runs \
  -H "Content-Type: application/json" \
  -d '{"query":"Create a checklist for renewing my passport.","task_id":"passport_renewal","mode":"before"}'

curl -X POST http://127.0.0.1:8000/api/runs \
  -H "Content-Type: application/json" \
  -d '{"query":"Create a checklist for renewing my passport.","task_id":"passport_renewal","mode":"after"}'
```

`mode` also accepts the internal names `baseline` (= before) and
`evidence_first` (= after).

## Expected trace stages

Both versions share one pipeline; the trace (local mirror below) must show:

```
gen_ai.invoke_agent ProofRoute
├── gen_ai.chat planner
├── gen_ai.execute_tool search_synthetic_corpus
├── gen_ai.chat claim_extractor (extraction)
├── gen_ai.execute_tool handoff_provenance
├── gen_ai.execute_tool verify_claim_evidence (per claim)
├── gen_ai.execute_tool finalize_answer
└── gen_ai.execute_tool build_action_plan
```

Key attributes: `proofroute.version` (`before`/`after`), `proofroute.release`
(`proofroute@before` / `proofroute@after`), `proofroute.stage`,
`proofroute.provenance.loss_detected`, `proofroute.provenance.missing_fields`,
`proofroute.provenance.source_id_before/after`,
`proofroute.provenance.hash_before/after`, `proofroute.source.hash_matches`,
`proofroute.source.freshness`, `proofroute.finalizer.blocked`, and root counts
`proofroute.claims.*`, `proofroute.provenance_losses`,
`proofroute.provenance_completeness`, `proofroute.grounding.rate`.

## Local trace mirror (no DSN)

Without `SENTRY_DSN`, spans are recorded in the local SQLite trace mirror and
the UI labels them "local trace mirror". No events are sent anywhere.

## Optional Sentry DSN

```bash
# .env
SENTRY_DSN=https://...@...
SENTRY_ENVIRONMENT=development
```

With a valid DSN the same spans are sent to Sentry under the per-version
releases above. The DSN is never exposed in HTML, JavaScript, or API
responses (the config endpoint reports only enabled/release/sample rate).

## Provider policy (offline behavior)

- `LLM_PROVIDER=synthetic` — always the deterministic local provider; no
  network calls.
- `LLM_PROVIDER=openai` — use the configured OpenAI-compatible provider.
- `LLM_PROVIDER=auto` — use OpenAI only when `OPENAI_API_KEY` is explicitly
  set; otherwise synthetic, silently.

## Privacy limitations

Requests are screened for emails, phone numbers, identity-document numbers,
and dates of birth before any model call; matches are rejected with HTTP 422.
The corpus is entirely fictional (Atlasia), URLs use `.invalid`, and no real
personal data is collected, stored, traced, or sent to a model. The trace
mirror can still contain query text, so treat a self-hosted database as
operational data.
