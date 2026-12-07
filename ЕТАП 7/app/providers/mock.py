import hashlib
import time

from app.baseline import analyze_text
from app.models import ProviderRequest, ProviderResponse
from app.providers.base import ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class MockProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry
        self.calls = 0

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.calls += 1
        started = time.perf_counter()
        self.telemetry.event(
            request.request_id,
            "provider",
            "generation_started",
            provider="mock",
            model=request.model,
        )

        should_fail = self._should_fail(request.request_id)
        if should_fail and self.settings.mock_failure_kind != "invalid_json":
            if self.settings.mock_failure_kind == "timeout" and self.settings.mock_delay_ms:
                time.sleep(
                    min(
                        self.settings.mock_delay_ms / 1000,
                        request.timeout_s,
                    )
                )
            self._raise_configured_failure(request.request_id)

        delay_s = self.settings.mock_delay_ms / 1000
        if delay_s > request.timeout_s:
            time.sleep(request.timeout_s)
            self._raise_timeout(request.request_id)
        if delay_s:
            time.sleep(delay_s)

        if should_fail and self.settings.mock_failure_kind == "invalid_json":
            output = "{not valid json"
        else:
            output = analyze_text(request.text).model_dump_json()

        response = ProviderResponse(
            output=output,
            provider="mock",
            model=request.model,
        )
        self.telemetry.event(
            request.request_id,
            "provider",
            "generation_completed",
            provider="mock",
            model=request.model,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return response

    def _should_fail(self, request_id: str) -> bool:
        rate = self.settings.mock_failure_rate
        if rate <= 0:
            return False
        if rate >= 1:
            return True
        value = int.from_bytes(
            hashlib.sha256(request_id.encode("utf-8")).digest()[:8],
            byteorder="big",
        ) / (2**64)
        return value < rate

    def _raise_configured_failure(self, request_id: str) -> None:
        kind = self.settings.mock_failure_kind
        failures = {
            "timeout": ("timeout", "Час очікування провайдера вичерпано", True, 504),
            "rate_limit": ("rate_limit", "Забагато запитів; спробуй пізніше", True, 429),
            "auth": ("auth", "Помилка автентифікації провайдера", False, 502),
            "unavailable": ("provider_unavailable", "Провайдер тимчасово недоступний", True, 503),
            "invalid_json": ("invalid_output", "Провайдер повернув невалідну структуру", False, 502),
            "mid_stream": ("provider_interrupted", "Відповідь провайдера перервалася", True, 503),
        }
        error_kind, message, retryable, status_code = failures[kind]
        self.telemetry.event(
            request_id,
            "provider",
            "generation_failed",
            kind=error_kind,
        )
        raise ProviderError(
            error_kind,
            message,
            retryable=retryable,
            status_code=status_code,
            retry_after_s=1 if kind == "rate_limit" else None,
        )

    def _raise_timeout(self, request_id: str) -> None:
        self.telemetry.event(
            request_id,
            "provider",
            "generation_failed",
            kind="timeout",
        )
        raise ProviderError(
            "timeout",
            "Час очікування провайдера вичерпано",
            retryable=True,
            status_code=504,
        )
