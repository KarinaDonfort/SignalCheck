import time
import threading

import pytest
from fastapi.testclient import TestClient

from app.baseline import analyze_text
from app.main import create_app
from app.models import ProviderResponse, StructuredAnalysis
from app.providers.base import ProviderError
from app.settings import Settings
from app.storage import MemoryStorage


class BaselineProvider:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, request):
        self.calls += 1
        return ProviderResponse(
            output=analyze_text(request.text).model_dump_json(),
            provider="mock",
            model=request.model,
        )


class FailingProvider:
    def generate(self, request):
        raise ProviderError(
            "provider_unavailable",
            "Провайдер тимчасово недоступний.",
            retryable=True,
            status_code=503,
        )


class UncertainProvider:
    def generate(self, request):
        result = StructuredAnalysis(
            risk_level="low",
            risk_label="Явних сигналів не знайдено",
            score=0,
            indicators=[],
            next_steps=["Перевір повідомлення через офіційний канал."],
            disclaimer="Це попередня перевірка.",
            insufficient_data=True,
            missing_data=["контекст відправника"],
        )
        return ProviderResponse(
            output=result.model_dump_json(),
            provider="mock",
            model=request.model,
        )


class BlockingProvider:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def generate(self, request):
        self.started.set()
        if not self.release.wait(timeout=5):
            raise ProviderError(
                "timeout",
                "Перевищено час очікування.",
                retryable=True,
                status_code=504,
            )
        return ProviderResponse(
            output=analyze_text(request.text).model_dump_json(),
            provider="mock",
            model=request.model,
        )


def build_settings() -> Settings:
    return Settings(
        llm_provider="mock",
        llm_model="signalcheck-mock-v1",
        db_path=":memory:",
        log_file=None,
        app_version="test",
    )


def wait_for_terminal_job(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(0.01)
    pytest.fail("Завдання не завершилося за 3 секунди")


def test_full_analysis_job_flow_is_idempotent_and_returns_saved_result():
    provider = BaselineProvider()
    storage = MemoryStorage()
    app = create_app(
        settings=build_settings(),
        storage=storage,
        provider=provider,
    )
    text = "Терміново надішліть одноразовий код із SMS."
    headers = {"Idempotency-Key": "pr17-success-flow-key"}

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        limits = client.get("/api/ui-config").json()
        assert limits == {
            "analysis_text": {"min_length": 12, "max_length": 5000},
            "advice_query": {"min_length": 3, "max_length": 500},
        }

        accepted = client.post(
            "/api/jobs",
            headers=headers,
            json={"text": text},
        )
        assert accepted.status_code == 202
        job_id = accepted.json()["id"]
        completed = wait_for_terminal_job(client, job_id)

        assert completed["status"] == "succeeded"
        assert completed["result"]["request_id"] == completed["request_id"]
        assert completed["result"]["risk_level"] == "high"
        assert completed["result"]["provenance"] == {
            "method": "provider_reconciled_with_local_rules",
            "provider": "mock",
            "model": "signalcheck-mock-v1",
            "provider_kind": "mock",
        }
        assert all(
            item["evidence"] in text
            for item in completed["result"]["indicators"]
        )

        events = client.get(f"/api/jobs/{job_id}/events")
        assert events.status_code == 200
        assert events.headers["content-type"].startswith("text/event-stream")
        assert "event: update" in events.text
        assert "Аналіз завершено." in events.text

        duplicate = client.post(
            "/api/jobs",
            headers=headers,
            json={"text": text},
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["id"] == job_id
        assert provider.calls == 1
        assert len(storage.records) == 1

        conflict = client.post(
            "/api/jobs",
            headers=headers,
            json={"text": "Інший текст для цієї ж операції."},
        )
        assert conflict.status_code == 409
        assert conflict.json()["error"]["kind"] == "idempotency_conflict"


def test_job_validation_and_provider_failure_return_degraded_result():
    storage = MemoryStorage()
    app = create_app(
        settings=build_settings(),
        storage=storage,
        provider=FailingProvider(),
    )

    with TestClient(app) as client:
        invalid = client.post(
            "/api/jobs",
            headers={"Idempotency-Key": "pr17-invalid-flow-key"},
            json={"text": "short"},
        )
        assert invalid.status_code == 422
        assert invalid.json()["error"]["fields"]["text"]
        assert invalid.json()["error"]["request_id"] == invalid.headers["X-Request-ID"]

        accepted = client.post(
            "/api/jobs",
            headers={"Idempotency-Key": "pr17-failure-flow-key"},
            json={"text": "Перевірка з помилкою провайдера."},
        )
        assert accepted.status_code == 202
        job = wait_for_terminal_job(client, accepted.json()["id"])
        assert job["status"] == "succeeded"
        assert job["result"]["provenance"]["provider_kind"] == "degraded"
        assert job["error"] is None
        assert len(storage.records) == 1


def test_cancellation_discards_result_and_does_not_store_metadata():
    provider = BlockingProvider()
    storage = MemoryStorage()
    app = create_app(
        settings=build_settings(),
        storage=storage,
        provider=provider,
    )

    try:
        with TestClient(app) as client:
            accepted = client.post(
                "/api/jobs",
                headers={"Idempotency-Key": "pr17-cancel-flow-key"},
                json={"text": "Перевірка для тесту скасування."},
            )
            assert accepted.status_code == 202
            job_id = accepted.json()["id"]
            assert provider.started.wait(timeout=2)

            cancellation = client.post(f"/api/jobs/{job_id}/cancel")
            assert cancellation.status_code == 202
            assert cancellation.json()["cancellation_requested"] is True

            provider.release.set()
            job = wait_for_terminal_job(client, job_id)
            assert job["status"] == "cancelled"
            assert job["result"] is None
            assert storage.records == {}
    finally:
        provider.release.set()


def test_analysis_response_reports_provenance_and_uncertainty():
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=UncertainProvider(),
    )

    with TestClient(app) as client:
        model_response = client.post(
            "/api/analyze",
            json={"text": "Звичайний текст для невизначеної перевірки."},
        )
        baseline_response = client.post(
            "/api/analyze/baseline",
            json={"text": "Звичайний текст для невизначеної перевірки."},
        )

    assert model_response.status_code == 200
    result = model_response.json()
    assert result["provenance"]["provider"] == "mock"
    assert result["provenance"]["method"] == "provider_reconciled_with_local_rules"
    assert result["insufficient_data"] is True
    assert result["missing_data"] == ["контекст відправника"]
    assert baseline_response.status_code == 200
    assert baseline_response.json()["provenance"] == {
        "method": "local_rules",
        "provider": "local",
        "model": "signalcheck-baseline-v1",
        "provider_kind": "degraded",
    }
