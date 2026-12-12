#!/usr/bin/env python3
"""Create the SQLite schema and load the synthetic corpus.

Usage:
    python seed_data.py            # idempotent; skips existing data
    python seed_data.py --reset    # wipe corpus, runs, and spans first
"""

from __future__ import annotations

import argparse
import sys

from app import db
from app.config import settings
from app.seed import seed_database


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed the ProofRoute database.")
    parser.add_argument("--reset", action="store_true", help="Delete runs and corpus before seeding.")
    args = parser.parse_args()

    db.init_db()
    with db.session() as conn:
        result = seed_database(conn, reset=args.reset)
        stats = db.corpus_stats(conn)

    print(f"Database: {settings.db_path}")
    if result.get("skipped"):
        print("Corpus already present; nothing was duplicated.")
    else:
        print(
            f"Seeded {result['documents']} synthetic documents, "
            f"{result['sections']} sections, and {result['cases']} benchmark cases."
        )
    print(
        f"Corpus now has {stats['documents']} documents "
        f"({stats['current_documents']} current) and {stats['sections']} sections."
    )
    print("\nNext steps:")
    print("  uvicorn app.main:app --reload")
    print("  open http://127.0.0.1:8000")
    print("  pytest -q")
    return 0


if __name__ == "__main__":
    sys.exit(main())
