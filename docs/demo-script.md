# Demo script (60–90 seconds)

Total runtime target: ~75 seconds. App running locally:
`LLM_PROVIDER=synthetic uvicorn app.main:app --host 127.0.0.1 --port 8000`.

## 0:00–0:08 — Open the application

- Open http://127.0.0.1:8000.
- Say: "ProofRoute turns a request into a checklist where every item carries
  its own evidence receipt — or gets refused."
- The passport renewal task is pre-selected with the query filled in.

## 0:08–0:28 — Run the BEFORE version (reproduce the silent bug)

- Click **Before · reproduce the bug**, then **Run agent**.
- Point at the banner: **UNVERIFIABLE CHECKLIST PRODUCED**.
- Say: "It looks finished. But every item is unsupported — the agent retrieved
  the right passages and still cannot prove a single requirement."
- Scroll one card: requirement present, source title present, no quote, no
  section, claim receipt incomplete (evidence hash missing).

## 0:28–0:48 — Open the trace waterfall, find the loss

- Scroll to the trace (or click the handoff span).
- Walk the green spans: planner, retrieval, extraction.
- Expand `execute_tool handoff_provenance`. Highlight:
  `proofroute.provenance.hash_before = sha256:…`,
  `proofroute.provenance.hash_after = missing`,
  `proofroute.provenance.loss_detected = true`,
  `proofroute.finalizer.blocked = false`.
- Say: "Every tool call was green except one. The bug was not retrieval — it
  was a provenance handoff."

## 0:48–1:08 — Run the AFTER version (same claim, blocked safely)

- Click **After · enforce provenance**, run the same query.
- Show the banner: **CLAIM BLOCKED SAFELY** items withheld; the passport
  photo item is STALE (R1 superseded by R3) with a visible newer-source note.
- Open one claim receipt panel: source id, revision 3, section, evidence
  hash, recomputed hash, hash match ✓, freshness current.
- Re-open the trace: `loss_detected = false`, `receipts_validated = true`.

## 1:08–1:25 — Benchmark comparison

- Switch to the Benchmark tab, click **Run benchmark**.
- Show the two mode cards (Before vs After pass rates) and the delta chips:
  provenance losses, incomplete receipts accepted, median latency, tokens.
- Scroll to **Adversarial receipt cases**: missing hash, wrong hash, wrong
  section, wrong source version — before presents them unverifiable, after
  blocks or flags every one.

## 1:25–1:35 — Sentry (if configured) and close

- If `SENTRY_DSN` is set: click **Open in Sentry** on a run and show the same
  waterfall under release `proofroute@before` / `proofroute@after`.
- Otherwise say: "No DSN here, so this is the local trace mirror — identical
  spans, stored locally."
- Close: "Same corpus, same retrieval, same model. One handoff preserved its
  receipts — and the checklist became provable."
