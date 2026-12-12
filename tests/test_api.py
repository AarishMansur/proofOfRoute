"""HTTP API smoke tests, including the privacy guard and the trace mirror."""

from __future__ import annotations

from app.agent import DISCLAIMER

PASSPORT_QUERY = "Create a checklist for renewing my passport."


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


