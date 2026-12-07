import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.baseline import analyze_text
from app.main import create_app
from app.models import ProviderResponse, StructuredAnalysis
from app.providers.base import ProviderError
from app.storage import MemoryStorage
from tests.conftest import build_settings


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


class MissingDataProvider:
    def generate(self, request):
        return ProviderResponse(
            output=StructuredAnalysis(
                risk_level="low",
                risk_label="Недостатньо даних",
                score=0,
                indicators=[],
                next_steps=["Не можу визначити без додаткових джерел."],
                disclaimer="Це попередня перевірка.",
                insufficient_data=True,
                missing_data=["контекст відправника", "джерело оплати"],
            ).model_dump_json(),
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


class BlockingProvider:
    def __init__(self) -> None:
        self.started = threading.Event()
        self.release = threading.Event()

    def generate(self, request):
        self.started.set()
        if not self.release.wait(timeout=2):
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


def wait_job(client: TestClient, job_id: str) -> dict:
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed", "cancelled"}:
            return job
        time.sleep(0.01)
    pytest.fail("Завдання не завершилося")


def test_happy_path_api_job_flow():
    provider = BaselineProvider()
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=provider,
    )
    text = "Терміново надішліть одноразовий код із SMS."
    with TestClient(app) as client:
        accepted = client.post(
            "/api/jobs",
            headers={"Idempotency-Key": "stage7-happy-job"},
            json={"text": text},
        )
        assert accepted.status_code == 202
        completed = wait_job(client, accepted.json()["id"])
        assert completed["status"] == "succeeded"
        assert completed["result"]["risk_level"] == "high"
        assert provider.calls == 1


def test_missing_information_path():
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=MissingDataProvider(),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Дай висновок про невідомий переказ без контексту."},
        )
    assert response.status_code == 200
    payload = response.json()
    assert payload["insufficient_data"] is True
    assert payload["missing_data"]
    assert payload["risk_level"] == "low"


def test_additional_component_failure_uses_local_degradation():
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=FailingProvider(),
    )
    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Терміново надішліть одноразовий код із SMS."},
        )
    assert response.status_code == 200
    assert response.json()["provenance"]["provider_kind"] == "degraded"
    assert response.json()["risk_level"] == "high"


def test_job_cancellation_before_provider_result():
    provider = BlockingProvider()
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=provider,
    )
    with TestClient(app) as client:
        accepted = client.post(
            "/api/jobs",
            headers={"Idempotency-Key": "stage7-cancel-job"},
            json={"text": "Терміново надішліть одноразовий код із SMS."},
        )
        job_id = accepted.json()["id"]
        assert provider.started.wait(timeout=1)
        cancelled = client.post(f"/api/jobs/{job_id}/cancel")
        assert cancelled.status_code == 202
        provider.release.set()
        completed = wait_job(client, job_id)
        assert completed["status"] == "cancelled"