"""HTTP API smoke tests, including the privacy guard and the trace mirror."""

from __future__ import annotations

from app.agent import DISCLAIMER

PASSPORT_QUERY = "Create a checklist for renewing my passport."


def test_sentry_log_helper_sends_only_primitive_attributes(monkeypatch):
    from types import SimpleNamespace
    from app import telemetry

    calls = {}

    def info(message, *, attributes):
        calls["message"] = message
        calls["attributes"] = attributes

    monkeypatch.setattr(telemetry, "SENTRY_AVAILABLE", True)
    monkeypatch.setattr(
        telemetry,
        "sentry_sdk",
        SimpleNamespace(logger=SimpleNamespace(info=info)),
    )
    monkeypatch.setattr(
        telemetry,
        "settings",
        SimpleNamespace(sentry_enabled=True),
    )

    telemetry.capture_log(
        "info",
        "ProofRoute test completed",
        attributes={
            "task_id": "passport",
            "duration_ms": 42,
            "metadata": {"query": "private"},
        },
    )

    assert calls["message"] == "ProofRoute test completed"
    assert calls["attributes"] == {"task_id": "passport", "duration_ms": 42}


def test_healthz_reports_a_seeded_corpus(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["documents"] == 12
    assert data["seed_required"] is False


def test_config_exposes_provider_policy_and_disclaimer(client):
    response = client.get("/api/config")

    assert response.status_code == 200
    data = response.json()
    assert data["provider"]["effective"] == "synthetic"
    assert data["sentry"]["enabled"] is False
    assert data["freshness_months"] == 18
    assert data["disclaimer"] == DISCLAIMER
    assert data["corpus"]["documents"] == 12
    assert data["corpus"]["sections"] == 61


def test_tasks_include_document_and_requirement_counts(client):
    response = client.get("/api/tasks")

    assert response.status_code == 200
    tasks = response.json()["tasks"]
    assert len(tasks) == 4
    for task in tasks:
        assert task["document_count"] == 3
        assert task["requirement_count"] >= 6


def test_document_list_and_detail(client):
    listing = client.get("/api/documents").json()["documents"]
    assert len(listing) == 12
    assert all(document["is_synthetic"] is True for document in listing)
    assert all(document["source_url"].startswith("https://demo.invalid/") for document in listing)
    assert all(document["body"] is None for document in listing)

    detail = client.get("/api/documents/DOC-PPT-011-R3")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["document"]["id"] == "DOC-PPT-011-R3"
    assert "[SYNTHETIC DEMONSTRATION DOCUMENT" in payload["document"]["body"]
    assert len(payload["sections"]) == 9


def test_index_page_and_security_headers(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Answers with receipts" in response.text
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in response.headers["content-security-policy"]


def test_run_endpoint_returns_checklist_and_trace(client):
    response = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal", "mode": "evidence_first"},
    )

    assert response.status_code == 200
    data = response.json()
    answer = data["answer"]
    assert answer["counts"]["VERIFIED"] == 8
    assert answer["counts"]["UNSUPPORTED"] == 1
    assert len(answer["checklist"]) == 10
    assert len(answer["refused_items"]) == 1
    assert data["trace_id"]
    assert len(data["spans"]) >= 15
    assert data["sentry_url"] is None
    assert data["metrics"]["provider"] == "synthetic"


def test_run_endpoint_blocks_personal_data(client):
    response = client.post(
        "/api/runs",
        json={
            "query": "Renew my passport and email me at alex@example.com.",
            "task_id": "passport_renewal",
            "mode": "evidence_first",
        },
    )

    assert response.status_code == 422
    assert "does not collect personal information" in response.json()["detail"]
    assert "email" in response.json()["detail"].lower()


def test_run_endpoint_rejects_unknown_task_and_mode(client):
    unknown = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "not_a_task", "mode": "evidence_first"},
    )
    assert unknown.status_code == 404

    bad_mode = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal", "mode": "magic"},
    )
    assert bad_mode.status_code == 422


def test_compare_endpoint_shows_both_agents_in_one_trace(client):
    response = client.post(
        "/api/compare",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal"},
    )

    assert response.status_code == 200
    data = response.json()
    answer = data["answer"]
    assert answer["baseline"]["counts"]["UNSUPPORTED"] == 11
    assert answer["baseline"]["counts"]["VERIFIED"] == 0
    assert answer["evidence_first"]["counts"]["VERIFIED"] == 8
    comparison = answer["comparison"]
    assert comparison["unsupported_presented_baseline"] == 11
    assert comparison["refused_evidence"] == 1
    assert comparison["coverage_evidence"] == 1.0
    assert comparison["provenance_preserved_baseline"] == 0
    assert comparison["provenance_preserved_evidence"] == 10
    assert comparison["handoff_fields_dropped_baseline"] == [
        "doc_id",
        "section_id",
        "quote",
        "requirement_key",
    ]
    assert answer["baseline"]["refused"] is False
    assert answer["evidence_first"]["refused"] is False
    assert len(data["spans"]) >= 36

    trace_id = data["trace_id"]
    trace = client.get(f"/api/traces/{trace_id}")
    assert trace.status_code == 200
    trace_data = trace.json()
    assert len(trace_data["runs"]) == 1
    assert trace_data["spans"]


def test_scope_check_explains_refusal_without_a_model_call(client):
    response = client.get(
        "/api/scope-check",
        params={
            "task_id": "passport_renewal",
            "query": "Can I get a same-day passport at the Atlasia embassy in another country?",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["in_scope"] is False
    assert "embassy" in data["reason"].lower()
    assert "embassy" in data["hard_terms"]


def test_run_history_and_run_detail(client):
    created = client.post(
        "/api/runs",
        json={"query": PASSPORT_QUERY, "task_id": "passport_renewal", "mode": "evidence_first"},
    ).json()

    listing = client.get("/api/runs?limit=5")
    assert listing.status_code == 200
    runs = listing.json()["runs"]
    assert any(run["id"] == created["id"] for run in runs)

    detail = client.get(f"/api/runs/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["answer"]["counts"]["VERIFIED"] == 8


def test_benchmark_latest_returns_the_saved_run(client, benchmark_run):
    response = client.get("/api/benchmark/latest")

    assert response.status_code == 200
    data = response.json()
    assert data["id"] == benchmark_run["id"]
    assert data["answer"]["modes"]["evidence_first"]["pass_rate"] == 1.0
    assert len(data["spans"]) > 200


def test_diagnostics_reports_persisted_runs_and_spans(client):
    response = client.get("/api/diagnostics")

    assert response.status_code == 200
    data = response.json()
    assert data["provider"] == "synthetic"
    assert data["corpus"]["documents"] == 12
    assert data["runs"] >= 1
    assert data["spans"] >= 1
