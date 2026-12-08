import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from app.storage import MemoryStorage
from tests.conftest import build_advice_search, build_settings


def test_health_ui_and_advice_contract(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    assert {"status", "version", "provider", "model", "mode", "storage", "extra", "uptime_s"} <= health.json().keys()
    assert "api_key" not in health.text

    limits = client.get("/api/ui-config")
    assert limits.status_code == 200
    assert limits.json() == {
        "analysis_text": {"min_length": 12, "max_length": 5000},
        "advice_query": {"min_length": 3, "max_length": 500},
    }

    advice = client.post(
        "/api/advice/search",
        json={"query": "Що робити із SMS-кодом"},
    )
    assert advice.status_code == 200
    payload = advice.json()
    assert set(payload) == {"model", "results", "cached"}
    assert len(payload["results"]) <= 6
    assert all({"id", "title", "summary", "source_name", "source_url"} <= item.keys() for item in payload["results"])


def test_sync_contract_success_validation_and_error_shape(client):
    success = client.post(
        "/api/analyze",
        json={"text": "Терміново надішліть одноразовий код із SMS."},
    )
    assert success.status_code == 200
    payload = success.json()
    required = {
        "request_id", "risk_level", "risk_label", "score", "indicators",
        "next_steps", "disclaimer", "insufficient_data", "missing_data", "provenance",
    }
    assert required <= payload.keys()
    assert set(payload["provenance"]) == {"method", "provider", "model", "provider_kind"}

    invalid = client.post("/api/analyze", json={"text": "short"})
    assert invalid.status_code == 422
    error = invalid.json()["error"]
    assert {"kind", "message", "retryable", "request_id", "fields", "retry_after_s"} <= error.keys()
    assert error["kind"] == "validation_error"
    assert "text" in error["fields"]


def test_too_long_and_control_character_inputs_are_rejected(client, mock_app):
    too_long = client.post("/api/analyze", json={"text": "А" * 5001})
    assert too_long.status_code == 422
    hidden = client.post(
        "/api/analyze",
        json={"text": "Валідний текст\u0000з прихованою послідовністю"},
    )
    assert hidden.status_code == 422
    _, provider = mock_app
    assert provider.calls == 0


def test_job_contract_idempotency_foreign_id_and_cancel(client):
    key = "contract-job-key-12345"
    text = "Терміново надішліть одноразовий код із SMS."
    created = client.post(
        "/api/jobs",
        headers={"Idempotency-Key": key},
        json={"text": text},
    )
    assert created.status_code == 202
    job = created.json()
    assert {"id", "status", "request_id", "created_at", "updated_at", "cancellation_requested"} <= job.keys()
    job_id = job["id"]

    repeated = client.post(
        "/api/jobs",
        headers={"Idempotency-Key": key},
        json={"text": text},
    )
    assert repeated.status_code == 200
    assert repeated.json()["id"] == job_id

    conflict = client.post(
        "/api/jobs",
        headers={"Idempotency-Key": key},
        json={"text": "Інший текст для цього ж ключа."},
    )
    assert conflict.status_code == 409

    unknown = client.get("/api/jobs/not-a-real-job")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["kind"] == "not_found"

    cancel_unknown = client.post("/api/jobs/not-a-real-job/cancel")
    assert cancel_unknown.status_code == 404


def test_readiness_without_provider_call_and_snapshot(client):
    ready = client.get("/api/ready")
    assert ready.status_code == 200
    assert ready.json()["storage"] == "ok"

    snapshot_path = Path(__file__).resolve().parents[2] / "docs" / "openapi.json"
    saved = json.loads(snapshot_path.read_text(encoding="utf-8"))
    current = client.app.openapi()
    saved.pop("info", None)
    current.pop("info", None)
    assert current == saved