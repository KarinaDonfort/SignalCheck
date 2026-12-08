import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.settings import Settings, SettingsError
from app.storage import MemoryStorage
from tests.conftest import build_settings


def test_production_settings_require_demo_token_and_cors():
    with pytest.raises(SettingsError):
        Settings.from_env(
            {
                "LLM_PROVIDER": "mock",
                "LLM_MODEL": "signalcheck-mock-v1",
                "APP_ENV": "production",
                "DEMO_TOKEN": "",
                "CORS_ORIGINS": "https://example.com",
                "DB_PATH": ":memory:",
            }
        )

    with pytest.raises(SettingsError):
        Settings.from_env(
            {
                "LLM_PROVIDER": "mock",
                "LLM_MODEL": "signalcheck-mock-v1",
                "APP_ENV": "production",
                "DEMO_TOKEN": "demo-secret",
                "CORS_ORIGINS": "",
                "DB_PATH": ":memory:",
            }
        )


def test_production_settings_accept_port_commit_and_data_dir():
    settings = Settings.from_env(
        {
            "LLM_PROVIDER": "mock",
            "LLM_MODEL": "signalcheck-mock-v1",
            "APP_ENV": "production",
            "DEMO_TOKEN": "demo-secret",
            "CORS_ORIGINS": "https://example.com",
            "HOST": "0.0.0.0",
            "PORT": "10000",
            "DATA_DIR": "/data",
            "DB_PATH": "state/signalcheck.sqlite3",
            "RENDER_GIT_COMMIT": "abc123",
            "APP_VERSION": "dev",
            "LOG_FILE": "",
        }
    )
    assert settings.host == "0.0.0.0"
    assert settings.port == 10000
    assert settings.cors_origins == ("https://example.com",)
    assert settings.deployment_commit == "abc123"
    assert settings.db_path == "/data/signalcheck.sqlite3"


def test_demo_token_protects_ai_routes_but_not_health_or_baseline(mock_app):
    app, _ = mock_app
    app.state.settings = build_settings(
        app_env="production",
        demo_token="demo-secret",
        cors_origins=("https://example.com",),
        app_version="test-commit",
        llm_model="signalcheck-mock-v1",
    )
    protected_app = create_app(
        settings=app.state.settings,
        storage=app.state.storage,
        provider=app.state.provider,
        advice_search=app.state.advice_search,
    )

    with TestClient(protected_app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["extra"]["commit"]

        version = client.get("/api/version")
        assert version.status_code == 200
        assert version.json()["commit"] == "test-commit"

        denied = client.post(
            "/api/analyze",
            json={"text": "Терміново надішліть одноразовий код."},
        )
        assert denied.status_code == 401
        assert denied.json()["error"]["kind"] == "unauthorized"

        query_token_denied = client.get(
            "/api/jobs/nonexistent/events?demo_token=demo-secret",
        )
        assert query_token_denied.status_code == 401

        baseline = client.post(
            "/api/analyze/baseline",
            json={"text": "Терміново надішліть одноразовий код."},
        )
        assert baseline.status_code == 200

        allowed = client.post(
            "/api/analyze",
            headers={"X-Demo-Token": "demo-secret"},
            json={"text": "Терміново надішліть одноразовий код."},
        )
        assert allowed.status_code == 200
