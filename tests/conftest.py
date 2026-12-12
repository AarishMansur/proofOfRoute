"""Test configuration.

The tests always run against a throwaway SQLite database and the deterministic
synthetic provider.  Environment variables are set *before* importing any app
module so that ``app.config.settings`` is built from the test values.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="proofroute-tests-"))
os.environ["PROOFROUTE_DB"] = str(_TMP_DIR / "proofroute-test.db")
os.environ["LLM_PROVIDER"] = "synthetic"
os.environ["SENTRY_DSN"] = ""
os.environ["SENTRY_SEND_DEFAULT_PII"] = "false"
os.environ["PROOFROUTE_TRACE_CONTENT"] = "true"

import pytest  # noqa: E402

from app import db  # noqa: E402
from app.seed import seed_database  # noqa: E402


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    shutil.rmtree(_TMP_DIR, ignore_errors=True)


@pytest.fixture(scope="session")
def conn():
    """A seeded connection shared by the whole test session."""
    db.init_db()
    connection = db.connect()
    seed_database(connection, reset=True)
    try:
        yield connection
    finally:
        connection.close()


@pytest.fixture(scope="session")
def client(conn):  # noqa: ARG001 - the seeded DB must exist first
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def benchmark_run(conn):
    from app.benchmark import run_benchmark

    return run_benchmark(conn)
