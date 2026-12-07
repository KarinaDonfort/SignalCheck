from collections.abc import Iterable, Sequence

import pytest
from fastapi.testclient import TestClient

from app.advice import AdviceDocument, AdviceSearchService
from app.baseline import analyze_text
from app.main import create_app
from app.models import ProviderResponse
from app.settings import Settings
from app.storage import MemoryStorage


class FixedProvider:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, request):
        self.calls += 1
        return ProviderResponse(
            output=analyze_text(request.text).model_dump_json(),
            provider="mock",
            model=request.model,
        )


class FixedEncoder:
    def embed(self, texts: list[str]) -> Iterable[Sequence[float]]:
        return [[1.0, 0.0] if "оплат" in text.lower() or "код" in text.lower() else [0.0, 1.0] for text in texts]


def build_settings(**overrides) -> Settings:
    values = {
        "llm_provider": "mock",
        "llm_model": "signalcheck-mock-v1",
        "llm_api_key": "",
        "db_path": ":memory:",
        "log_file": None,
        "app_version": "stage7-test",
    }
    values.update(overrides)
    return Settings(**values)


def build_advice_search() -> AdviceSearchService:
    documents = [
        AdviceDocument(
            id="sms-code",
            title="Не передавай SMS-код",
            summary="SMS-код потрібен для підтвердження дії власнику.",
            source_name="НБУ",
            source_url="https://example.org/sms-code",
        ),
        AdviceDocument(
            id="payment-link",
            title="Не переходь за підозрілим посиланням",
            summary="Перевір оплату в офіційному застосунку.",
            source_name="НБУ",
            source_url="https://example.org/payment-link",
        ),
    ]
    return AdviceSearchService(documents, lambda: FixedEncoder())


@pytest.fixture
def mock_app():
    provider = FixedProvider()
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        provider=provider,
        advice_search=build_advice_search(),
    )
    return app, provider


@pytest.fixture
def client(mock_app):
    app, _ = mock_app
    with TestClient(app) as test_client:
        yield test_client