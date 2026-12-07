import json
import logging
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import AnalysisRecord, ProviderResponse, StructuredAnalysis
from app.settings import Settings, SettingsError
from app.storage import MemoryStorage, SQLiteStorage


class FixedOutputProvider:
    def __init__(self, output: StructuredAnalysis) -> None:
        self.output = output

    def generate(self, request):
        return ProviderResponse(
            output=self.output.model_dump_json(),
            provider="mock",
            model=request.model,
        )


def build_settings(**overrides):
    values = {
        "llm_provider": "mock",
        "llm_model": "signalcheck-mock-v1",
        "llm_api_key": "",
        "llm_timeout_s": 5,
        "db_path": ":memory:",
        "log_file": None,
        "app_version": "test",
        "mock_delay_ms": 0,
        "mock_failure_rate": 0,
        "mock_failure_kind": "unavailable",
    }
    values.update(overrides)
    return Settings(**values)


def test_api_request_uses_mock_and_logs_one_request_id(caplog):
    settings = build_settings()
    app = create_app(settings=settings, storage=MemoryStorage())

    with caplog.at_level(logging.INFO, logger="signalcheck"):
        with TestClient(app) as client:
            response = client.post(
                "/api/analyze",
                json={"text": "Терміново надішліть одноразовий код із SMS."},
            )

    assert response.status_code == 200
    result = response.json()
    request_id = response.headers["X-Request-ID"]
    assert result["risk_level"] == "high"
    assert result["request_id"] == request_id
    assert all(item["evidence"] in "Терміново надішліть одноразовий код із SMS." for item in result["indicators"])

    request_logs = [record.getMessage() for record in caplog.records if request_id in record.getMessage()]
    for layer in ("controller", "service", "orchestration", "gateway", "provider", "storage"):
        assert any(f'"layer":"{layer}"' in message for message in request_logs), layer


def test_baseline_preview_does_not_call_model_provider():
    app = create_app(
        settings=build_settings(
            mock_failure_rate=1,
            mock_failure_kind="unavailable",
        ),
        storage=MemoryStorage(),
    )
    text = "Терміново надішліть одноразовий код із SMS."

    with TestClient(app) as client:
        response = client.post("/api/analyze/baseline", json={"text": text})

    assert response.status_code == 200
    result = response.json()
    assert result["risk_level"] == "high"
    assert result["request_id"] == response.headers["X-Request-ID"]
    assert all(indicator["evidence"] in text for indicator in result["indicators"])
    assert app.state.provider.calls == 0


def test_application_service_runs_without_http():
    app = create_app(settings=build_settings(), storage=MemoryStorage())
    response = app.state.service.analyze(
        "Покупцю, перейдіть за посиланням для оплати передоплати на картку.",
        request_id="direct-service-test",
    )

    assert response.risk_level == "high"
    assert response.request_id == "direct-service-test"


def test_provider_failure_has_controlled_error_shape():
    settings = build_settings(
        mock_failure_rate=1,
        mock_failure_kind="rate_limit",
    )
    app = create_app(settings=settings, storage=MemoryStorage())

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Терміново перевір своє повідомлення."},
        )

    assert response.status_code == 429
    payload = response.json()
    assert payload["error"]["kind"] == "rate_limit"
    assert payload["error"]["retryable"] is True
    assert payload["error"]["request_id"] == response.headers["X-Request-ID"]
    assert "detail" not in payload
    assert app.state.service.orchestrator.gateway.provider_attempts == 1


def test_validation_error_uses_controlled_error_shape():
    app = create_app(settings=build_settings(), storage=MemoryStorage())

    with TestClient(app) as client:
        response = client.post("/api/analyze", json={"text": "short"})

    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["kind"] == "validation_error"
    assert payload["error"]["retryable"] is False
    assert payload["error"]["request_id"] == response.headers["X-Request-ID"]


def test_health_does_not_call_provider_or_expose_secret():
    settings = build_settings(llm_api_key="must-not-appear-in-health")
    app = create_app(settings=settings, storage=MemoryStorage())

    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["provider"] == "mock"
    assert payload["model"] == settings.llm_model
    assert payload["mode"] == "mock"
    assert payload["storage"] == "ok"
    assert payload["extra"]["index"] == "not_loaded"
    assert "must-not-appear-in-health" not in json.dumps(payload)
    assert app.state.provider.calls == 0


def test_sqlite_storage_persists_only_non_message_metadata(tmp_path):
    database_path = tmp_path / "signalcheck.sqlite3"
    storage = SQLiteStorage(str(database_path))
    storage.initialize()
    storage.save(
        AnalysisRecord(
            request_id="storage-test",
            created_at="2026-12-04T00:00:00+00:00",
            risk_level="low",
            indicator_count=0,
            provider="mock",
            model="signalcheck-mock-v1",
            latency_ms=1.5,
        )
    )

    with sqlite3.connect(database_path) as connection:
        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(analysis_records)")
        }
        count = connection.execute("SELECT COUNT(*) FROM analysis_records").fetchone()[0]

    assert count == 1
    assert "text" not in columns
    assert "evidence" not in columns
    assert storage.is_ready()


def test_non_mock_provider_requires_api_key():
    with pytest.raises(SettingsError, match="LLM_API_KEY"):
        Settings.from_env(
            {
                "LLM_PROVIDER": "gemini",
                "LLM_API_KEY": "",
            }
        )


def test_invalid_mock_output_is_a_controlled_provider_error():
    settings = build_settings(
        mock_failure_rate=1,
        mock_failure_kind="invalid_json",
    )
    app = create_app(settings=settings, storage=MemoryStorage())

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Терміново перевір своє повідомлення."},
        )

    assert response.status_code == 502
    payload = response.json()
    assert payload["error"]["kind"] == "invalid_output"
    assert payload["error"]["request_id"] == response.headers["X-Request-ID"]
    assert app.state.provider.calls == 2
    assert app.state.service.orchestrator.gateway.provider_attempts == 2


def test_provider_quote_not_found_in_input_is_rejected():
    settings = build_settings()
    invalid_output = StructuredAnalysis(
        risk_level="high",
        risk_label="Є серйозний сигнал ризику",
        score=80,
        indicators=[
            {
                "category": "credentials",
                "label": "Запит секретних даних",
                "evidence": "вигаданий фрагмент",
                "weight": 4,
            }
        ],
        next_steps=["Перевір повідомлення через офіційний канал."],
        disclaimer="Це попередня перевірка.",
        insufficient_data=False,
        missing_data=[],
    )
    app = create_app(
        settings=settings,
        storage=MemoryStorage(),
        provider=FixedOutputProvider(invalid_output),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Please share your CVV details now."},
        )

    assert response.status_code == 502
    assert response.json()["error"]["kind"] == "invalid_output"


def test_model_cannot_mark_explicit_credential_request_low_risk():
    model_output = StructuredAnalysis(
        risk_level="low",
        risk_label="Явних сигналів не знайдено",
        score=0,
        indicators=[],
        next_steps=["Перевірити повідомлення через офіційний канал."],
        disclaimer="Це попередня перевірка.",
        insufficient_data=False,
        missing_data=[],
    )
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=FixedOutputProvider(model_output),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Терміново! Надішліть одноразовий код із SMS для доступу."},
        )

    assert response.status_code == 200
    result = response.json()
    assert result["risk_level"] == "high"
    assert {"credentials", "urgency"} == {
        indicator["category"] for indicator in result["indicators"]
    }


def test_gemini_configuration_can_use_mock_provider_without_network():
    settings = build_settings(
        llm_provider="gemini",
        llm_model="configured-gemini-model",
        llm_api_key="test-key-not-used",
    )
    output = StructuredAnalysis(
        risk_level="high",
        risk_label="Є серйозний сигнал ризику",
        score=80,
        indicators=[
            {
                "category": "credentials",
                "label": "Запит секретних даних",
                "evidence": "CVV",
                "weight": 4,
            }
        ],
        next_steps=["Не передавай секретні дані."],
        disclaimer="Це попередня перевірка.",
        insufficient_data=False,
        missing_data=[],
    )
    app = create_app(
        settings=settings,
        storage=MemoryStorage(),
        provider=FixedOutputProvider(output),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Please share your CVV details now."},
        )

    assert response.status_code == 200

