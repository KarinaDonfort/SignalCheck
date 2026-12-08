from typing import Iterable, Sequence

from fastapi.testclient import TestClient

from app.advice import AdviceDocument, AdviceSearchError, AdviceSearchService
from app.main import create_app
from app.settings import Settings
from app.storage import MemoryStorage


class FixedEncoder:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> Iterable[Sequence[float]]:
        self.calls.append(texts)
        vectors = {
            "Безпечна оплата. Не надсилай коди.": [1.0, 0.0],
            "Перевір посилання. Не відкривай підозріле.": [0.0, 1.0],
            "Захисти акаунт. Увімкни двофакторний захист.": [-1.0, 0.0],
            "Як отримати оплату від покупця": [1.0, 0.0],
        }
        return [vectors[text] for text in texts]


class UnavailableEncoder:
    def embed(self, texts: list[str]) -> Iterable[Sequence[float]]:
        raise AdviceSearchError("Локальна модель тимчасово недоступна")


def build_documents() -> list[AdviceDocument]:
    return [
        AdviceDocument(
            id="payment",
            title="Безпечна оплата",
            summary="Не надсилай коди.",
            source_name="Джерело",
            source_url="https://example.org/payment",
        ),
        AdviceDocument(
            id="links",
            title="Перевір посилання",
            summary="Не відкривай підозріле.",
            source_name="Джерело",
            source_url="https://example.org/links",
        ),
        AdviceDocument(
            id="account",
            title="Захисти акаунт",
            summary="Увімкни двофакторний захист.",
            source_name="Джерело",
            source_url="https://example.org/account",
        ),
    ]


def build_settings() -> Settings:
    return Settings(
        llm_provider="mock",
        llm_model="signalcheck-mock-v1",
        db_path=":memory:",
        log_file=None,
        app_version="test",
    )


def test_search_ranks_relevant_advice_and_returns_verified_source():
    encoder = FixedEncoder()
    search = AdviceSearchService(build_documents(), lambda: encoder)

    results = search.search("Як отримати оплату від покупця")

    assert [result.id for result in results] == ["payment", "links", "account"]
    assert str(results[0].source_url) == "https://example.org/payment"
    assert len(encoder.calls) == 2


def test_search_result_cache_uses_hashes_and_supports_explicit_bypass():
    encoder = FixedEncoder()
    search = AdviceSearchService(build_documents(), lambda: encoder)

    first, first_cached = search.search_with_cache("Як отримати оплату від покупця")
    second, second_cached = search.search_with_cache("Як отримати оплату від покупця")
    bypassed, bypassed_cached = search.search_with_cache(
        "Як отримати оплату від покупця",
        bypass_cache=True,
    )

    assert [item.id for item in first] == [item.id for item in second] == [item.id for item in bypassed]
    assert not first_cached
    assert second_cached
    assert not bypassed_cached
    assert search.cache_hits == 1
    assert search.cache_misses == 2
    assert len(encoder.calls) == 3


def test_api_serves_local_search_with_three_results_and_source_links():
    encoder = FixedEncoder()
    search = AdviceSearchService(build_documents(), lambda: encoder)
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        advice_search=search,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/advice/search",
            json={"query": "Як отримати оплату від покупця"},
        )

    assert response.status_code == 200
    assert response.headers["X-Request-ID"]
    payload = response.json()
    assert payload["model"] == "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    assert len(payload["results"]) == 3
    assert payload["results"][0]["id"] == "payment"
    assert payload["results"][0]["source_url"] == "https://example.org/payment"
    assert payload["cached"] is False
    assert app.state.provider.calls == 0


def test_advice_validation_returns_controlled_error():
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        advice_search=AdviceSearchService(build_documents(), FixedEncoder),
    )

    with TestClient(app) as client:
        response = client.post("/api/advice/search", json={"query": "  "})

    assert response.status_code == 422
    assert response.json()["error"]["kind"] == "validation_error"
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]


def test_model_failure_returns_explicit_retryable_service_error():
    search = AdviceSearchService(build_documents(), UnavailableEncoder)
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        advice_search=search,
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/advice/search",
            json={"query": "Як отримати оплату від покупця"},
        )

    assert response.status_code == 503
    assert response.json()["error"]["kind"] == "advice_unavailable"
    assert response.json()["error"]["retryable"] is True
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert not search.is_loaded


def test_health_check_does_not_load_embedding_model():
    app = create_app(
        settings=build_settings(),
        storage=MemoryStorage(),
        advice_search=AdviceSearchService(build_documents(), FixedEncoder),
    )

    with TestClient(app) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["extra"]["index"] == "not_loaded"
    assert not app.state.advice_search.is_loaded
