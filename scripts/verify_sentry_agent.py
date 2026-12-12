#!/usr/bin/env python3
"""Send one real ProofRoute trace to Sentry and print its trace URL.

Usage:
    python scripts/verify_sentry_agent.py
    python scripts/verify_sentry_agent.py --mode evidence_first --task passport_renewal
    python scripts/verify_sentry_agent.py --mode compare --query "Create a checklist for renewing my passport."

The run uses the provider from `.env` (OpenAI when OPENAI_API_KEY is set,
otherwise the deterministic synthetic provider).  Either way, Sentry receives
the same gen_ai span tree.  Open the printed URL to screenshot the trace.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import sentry_sdk  # noqa: E402

from app import db, telemetry  # noqa: E402
from app.agent import execute_compare, execute_single  # noqa: E402
from app.config import settings  # noqa: E402
from app.seed import TASK_BY_ID, seed_database  # noqa: E402

DEFAULT_QUERY = "Create a checklist for renewing my passport."


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Sentry Agent Tracing.")
    parser.add_argument("--task", default="passport_renewal", choices=sorted(TASK_BY_ID))
    parser.add_argument("--mode", default="compare", choices=["compare", "evidence_first", "baseline"])
    parser.add_argument("--query", default=DEFAULT_QUERY)
    parser.add_argument("--conversation-id", default=None)
    parser.add_argument("--user-id", default=None)
    args = parser.parse_args()

    db.init_db()
    with db.session() as conn:
        if not db.load_documents(conn, args.task):
            print("Seeding the synthetic corpus...")
            seed_database(conn)

        status = telemetry.init_sentry()
        telemetry.SENTRY_STATUS.update(status)
        if not status.get("enabled"):
            print(f"Sentry is not configured: {status.get('reason')}")
            return 1

        model = (
            settings.openai_model
            if settings.effective_provider == "openai"
            else "proofroute-synthetic-v1"
        )
        print(f"Sentry: {status.get('reason')}")
        print(f"Provider: {settings.effective_provider} | model: {model}")

        kwargs = {
            "query": args.query,
            "task_id": args.task,
            "conversation_id": args.conversation_id,
            "user_id": args.user_id,
        }
        if args.mode == "compare":
            result = execute_compare(conn, **kwargs)
        else:
            result = execute_single(conn, mode=args.mode, **kwargs)

    sentry_sdk.flush(timeout=15)
    trace = result.get("metrics", {}).get("trace", {})
    print()
    print(f"Run:             {result.get('id')}")
    print(f"Trace id:        {trace.get('trace_id')}")
    print(f"Conversation:    {trace.get('conversation_id')}")
    print(f"Spans:           {trace.get('span_count')}")
    print(f"Open in Sentry:  {result.get('sentry_url')}")
    print()
    print("In Sentry: Explore -> Traces (AI Spans tab) and Explore -> Agents -> Conversations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
