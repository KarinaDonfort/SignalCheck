import io
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.baseline import analyze_text
from app.budget import DailyBudget
from app.error_catalog import ERROR_CATALOG
from eval.analyze import read_jsonl, summarize_events
from eval.replay_compare import replay_search
from eval.fault_injection import run_faults
from app.gateway import LLMGateway
from app.models import ProviderResponse
from app.providers.base import ProviderError
from app.resilience import CircuitBreaker, SlidingWindowRateLimiter
from app.settings import Settings, SettingsError
from app.telemetry import Telemetry
from app.main import create_app
from app.storage import MemoryStorage


class RetryOnceProvider:
    def __init__(self) -> None:
        self.calls = 0

    def generate(self, request):
        self.calls += 1
        if self.calls == 1:
            raise ProviderError(
                "rate_limit",
                "Retry later",
                retryable=True,
                status_code=429,
                retry_after_s=0,
            )
        return ProviderResponse(
            output=analyze_text(request.text).model_dump_json(),
            provider="mock",
            model=request.model,
        )


def build_settings(**overrides) -> Settings:
    values = {
        "llm_provider": "mock",
        "llm_model": "signalcheck-mock-v1",
        "llm_timeout_s": 1,
        "llm_total_timeout_s": 2,
        "retry_base_delay_s": 0,
        "retry_max_delay_s": 0,
        "log_file": None,
        "db_path": ":memory:",
        "app_version": "test",
    }
    values.update(overrides)
    return Settings(**values)


def test_gateway_retries_only_temporary_provider_failures():
    settings = build_settings()
    provider = RetryOnceProvider()
    gateway = LLMGateway(
        provider,
        settings,
        Telemetry(logging.getLogger("pr18-retry-test")),
        DailyBudget(1, 10),
    )

    response = gateway.generate("Синтетичний текст для перевірки.", "retry-test")
    gateway.finish_request("retry-test")

    assert response.provider == "mock"
    assert provider.calls == 2
    assert gateway.provider_attempts == 2


def test_gateway_does_not_retry_authentication_failure():
    class AuthFailureProvider:
        calls = 0

        def generate(self, request):
            self.calls += 1
            raise ProviderError(
                "auth",
                "Authentication failed",
                retryable=False,
                status_code=502,
            )

    provider = AuthFailureProvider()
    gateway = LLMGateway(
        provider,
        build_settings(),
        Telemetry(logging.getLogger("pr18-auth-test")),
        DailyBudget(1, 10),
    )

    with pytest.raises(ProviderError) as error:
        gateway.generate("Синтетичний текст для перевірки.", "auth-test")
    gateway.finish_request("auth-test")

    assert error.value.kind == "auth"
    assert provider.calls == 1


def test_gateway_enforces_total_provider_call_cap_per_request():
    provider = RetryOnceProvider()
    provider.calls = 1
    settings = build_settings(
        llm_max_attempts=1,
        llm_max_calls_per_request=2,
    )
    gateway = LLMGateway(
        provider,
        settings,
        Telemetry(logging.getLogger("pr18-call-cap-test")),
        DailyBudget(1, 10),
    )
    text = "Синтетичний текст для перевірки."

    gateway.generate(text, "call-cap-test")
    gateway.generate(text, "call-cap-test")
    with pytest.raises(ProviderError) as error:
        gateway.generate(text, "call-cap-test")
    gateway.finish_request("call-cap-test")

    assert error.value.kind == "call_limit"
    assert provider.calls == 3


def test_breaker_counts_availability_failures_not_auth_or_bad_output():
    breaker = CircuitBreaker("test", failure_threshold=2, recovery_timeout_s=0.1)

    assert not breaker.record_failure("auth")
    assert not breaker.record_failure("invalid_output")
    assert not breaker.record_failure("timeout")
    assert breaker.record_failure("rate_limit")
    assert breaker.snapshot()["state"] == "open"

    time.sleep(0.12)
    breaker.before_call()
    assert breaker.snapshot()["state"] == "half_open"
    breaker.record_success()
    assert breaker.snapshot()["state"] == "closed"


def test_client_rate_limit_and_error_catalogue_are_explicit():
    limiter = SlidingWindowRateLimiter(limit=1, window_s=30)

    assert limiter.check("test-client").allowed
    rejected = limiter.check("test-client")

    assert not rejected.allowed
    assert rejected.retry_after_s > 0
    assert ERROR_CATALOG["client_rate_limit"].status_code == 429
    assert ERROR_CATALOG["internal"].status_code == 500


def test_rate_limiter_caps_client_state():
    limiter = SlidingWindowRateLimiter(limit=2, window_s=30)
    limiter._max_clients = 1

    assert limiter.check("first").allowed
    blocked = limiter.check("second")

    assert not blocked.allowed
    assert blocked.retry_after_s > 0
    assert len(limiter._events) == 1


def test_daily_budget_reserves_call_slots_atomically():
    budget = DailyBudget(10, max_calls=1)

    def try_reserving():
        try:
            budget.start_call()
            return True
        except ProviderError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: try_reserving(), range(8)))

    assert sum(results) == 1


def test_daily_budget_reserves_estimated_cost_before_call():
    budget = DailyBudget(0.01, max_calls=10)
    budget.start_call(reserved_cost_usd=0.007)

    with pytest.raises(ProviderError) as error:
        budget.start_call(reserved_cost_usd=0.004)

    assert error.value.kind == "budget"
    budget.record_failed_call(reserved_cost_usd=0.007)
    with pytest.raises(ProviderError) as exhausted:
        budget.start_call(reserved_cost_usd=0.004)
    assert exhausted.value.retry_after_s > 0


def test_settings_reject_non_finite_timeout_values():
    with pytest.raises(SettingsError):
        Settings.from_env({"LLM_TIMEOUT_S": "inf"})


def test_telemetry_drops_unapproved_fields():
    output = io.StringIO()
    logger = logging.Logger("pr18-privacy-test")
    logger.addHandler(logging.StreamHandler(output))
    telemetry = Telemetry(logger)

    telemetry.event(
        "privacy-test",
        "provider",
        "generation_completed",
        model="fixture",
        duration_ms=12,
        text="PRIVATE_MESSAGE_MARKER",
        api_key="PRIVATE_KEY_MARKER",
    )

    record = output.getvalue()
    payload = json.loads(record)
    assert payload["duration_ms"] == 12
    assert "PRIVATE_MESSAGE_MARKER" not in record
    assert "PRIVATE_KEY_MARKER" not in record
    assert "text" not in payload
    assert "api_key" not in payload


def test_telemetry_analyzer_aggregates_without_emitting_event_contents():
    summary = summarize_events(
        [
            {"layer": "gateway", "event": "retry_scheduled"},
            {
                "layer": "gateway",
                "event": "provider_attempt_failed",
                "kind": "rate_limit",
            },
            {
                "layer": "gateway",
                "event": "provider_attempt_completed",
                "timestamp": "2026-12-08T01:00:00+02:00",
                "cost_usd": 0.001,
            },
            {
                "layer": "advice_search",
                "event": "search_completed",
                "cached": True,
            },
            {
                "layer": "advice_search",
                "event": "search_completed",
                "cached": False,
            },
        ]
    )

    assert summary["events"] == 5
    assert summary["retries_scheduled"] == 1
    assert summary["failures_by_kind"] == {"rate_limit": 1}
    assert summary["advice_cache"] == {"hits": 1, "misses": 1}
    assert summary["provider_cost_usd_by_utc_day"] == {
        "2026-12-07": 0.001
    }


def test_telemetry_analyzer_reads_jsonl_and_counts_malformed_rows(tmp_path):
    log_path = tmp_path / "synthetic.jsonl"
    log_path.write_text(
        '{"layer":"gateway","event":"retry_scheduled"}\n'
        'not valid json\n',
        encoding="utf-8",
    )

    records, malformed = read_jsonl([log_path])

    assert len(records) == 1
    assert records[0]["event"] == "retry_scheduled"
    assert malformed == 1


def test_expanded_advice_corpus_has_unique_ids_and_sms_topics():
    corpus_path = Path(__file__).resolve().parents[1] / "app" / "advice_corpus.json"
    documents = json.loads(corpus_path.read_text(encoding="utf-8"))
    ids = [document["id"] for document in documents]

    assert len(documents) == 18
    assert len(ids) == len(set(ids))
    assert "sms-code-never-transfer" in ids
    assert "sms-code-after-forward" in ids


def test_replay_comparison_keeps_advice_results_in_cache_and_bypass():
    cases = [
        {
            "id": "replay-1",
            "query": "Як отримати оплату від покупця",
            "expected_id": "payment-link",
        },
        {
            "id": "replay-2",
            "query": "Що робити після передачі одноразового коду",
            "expected_id": "sms-code",
        },
    ]

    report = replay_search(cases)

    assert report["all_cache_results_match"]
    assert report["cache_parity"] == 2
    assert all(row["cache_hit_flag"] for row in report["rows"])


def test_offline_fault_report_covers_all_supported_failure_modes():
    report = run_faults()

    assert report["failed"] == 0
    assert report["passed"] == 6
    assert {row["kind"] for row in report["rows"]} == {
        "timeout",
        "rate_limit",
        "auth",
        "unavailable",
        "invalid_json",
        "mid_stream",
    }


def test_medium_market_example_calculates_below_full_risk():
    text = (
        "Терміново! Для отримання коштів лише сьогодні відкрийте "
        "посилання для оплати та внесіть передоплату на картку."
    )

    result = analyze_text(text)

    assert result.risk_level == "medium"
    assert result.score == 70
    assert {item.category for item in result.indicators} == {
        "payment",
        "off_platform",
        "urgency",
    }


def test_ai_switch_returns_marked_local_result_without_provider_call():
    settings = build_settings(ai_enabled=False)
    app = create_app(settings=settings, storage=MemoryStorage())

    with TestClient(app) as client:
        response = client.post(
            "/api/analyze",
            json={"text": "Терміново передай одноразовий код."},
        )

    assert response.status_code == 200
    assert response.json()["provenance"]["provider_kind"] == "degraded"
    assert response.json()["risk_level"] == "high"
    assert app.state.provider.calls == 0


def test_client_rate_limit_returns_retry_after_header():
    app = create_app(
        settings=build_settings(client_rate_limit=1),
        storage=MemoryStorage(),
    )

    with TestClient(app) as client:
        first = client.post(
            "/api/analyze",
            json={"text": "Текст синтетичного повідомлення для тесту."},
        )
        second = client.post(
            "/api/analyze",
            json={"text": "Інший текст синтетичного повідомлення."},
        )

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.headers["Retry-After"]
    assert second.json()["error"]["kind"] == "client_rate_limit"
    assert second.json()["error"]["retry_after_s"] > 0
