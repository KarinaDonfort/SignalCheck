import random
import threading
import time

from app.budget import DailyBudget
from app.models import ProviderRequest, ProviderResponse
from app.prompting import render_analysis_messages
from app.providers.base import Provider, ProviderError
from app.resilience import CircuitBreaker, CircuitOpenError
from app.settings import Settings
from app.telemetry import Telemetry


class LLMGateway:
    def __init__(
        self,
        provider: Provider,
        settings: Settings,
        telemetry: Telemetry,
        budget: DailyBudget,
    ) -> None:
        self.provider = provider
        self.settings = settings
        self.telemetry = telemetry
        self.budget = budget
        self.responses: list[ProviderResponse] = []
        self.provider_attempts = 0
        self.breaker = CircuitBreaker(
            "llm_provider",
            settings.breaker_failure_threshold,
            settings.breaker_recovery_timeout_s,
        )
        self._semaphore = threading.BoundedSemaphore(
            settings.max_concurrent_provider_calls
        )
        self._lock = threading.Lock()
        self._request_deadlines: dict[str, float] = {}
        self._request_calls: dict[str, int] = {}

    def generate(self, text: str, request_id: str) -> ProviderResponse:
        deadline = self._deadline_for(request_id)
        last_error: ProviderError | None = None
        for attempt in range(1, self.settings.llm_max_attempts + 1):
            remaining_s = deadline - time.monotonic()
            if remaining_s <= 0:
                break
            with self._lock:
                total_calls = self._request_calls.get(request_id, 0)
                if total_calls >= self.settings.llm_max_calls_per_request:
                    raise ProviderError(
                        "call_limit",
                        "Досягнуто межу звертань до моделі для цієї перевірки.",
                        retryable=False,
                        status_code=429,
                    )
                attempt_number = total_calls + 1

            try:
                self.breaker.before_call()
            except CircuitOpenError as error:
                self.telemetry.event(
                    request_id,
                    "gateway",
                    "breaker_rejected_call",
                    dependency=error.dependency,
                    breaker="open",
                )
                raise ProviderError(
                    "circuit_open",
                    "Провайдер тимчасово недоступний; спробуй пізніше.",
                    retryable=True,
                    status_code=503,
                    retry_after_s=error.retry_after_s,
                ) from error

            queue_started = time.monotonic()
            acquired = self._semaphore.acquire(
                timeout=min(self.settings.provider_queue_timeout_s, remaining_s)
            )
            queue_ms = round((time.monotonic() - queue_started) * 1000, 2)
            if not acquired:
                self.breaker.record_failure("concurrency_limit")
                raise ProviderError(
                    "concurrency_limit",
                    "Зараз забагато одночасних перевірок; спробуй пізніше.",
                    retryable=True,
                    status_code=503,
                    retry_after_s=1,
                )

            try:
                remaining_s = deadline - time.monotonic()
                if remaining_s <= 0:
                    break
                try:
                    reservation = self._estimate_max_cost(text)
                    self.budget.start_call(reservation)
                except ProviderError as error:
                    self.breaker.record_failure(error.kind)
                    raise

                with self._lock:
                    self._request_calls[request_id] = total_calls + 1
                    self.provider_attempts += 1
                    total_calls += 1
                self.telemetry.event(
                    request_id,
                    "gateway",
                    "provider_attempt_started",
                    provider=self.settings.llm_provider,
                    model=self.settings.llm_model,
                    prompt_version=self.settings.prompt_version,
                    schema_version="signalcheck_analysis_v1",
                    attempt=attempt_number,
                    total_calls=total_calls,
                    queue_ms=queue_ms,
                    reserved_cost_usd=reservation,
                )
                started = time.monotonic()
                request = ProviderRequest(
                    request_id=request_id,
                    text=text,
                    model=self.settings.llm_model,
                    timeout_s=min(self.settings.llm_timeout_s, remaining_s),
                    attempt=attempt_number,
                    deadline_monotonic=deadline,
                )
                reservation_active = True
                try:
                    response = self.provider.generate(request)
                except ProviderError as error:
                    self.budget.record_failed_call(reservation)
                    reservation_active = False
                    last_error = error
                    opened = self.breaker.record_failure(error.kind)
                    self.telemetry.event(
                        request_id,
                        "gateway",
                        "provider_attempt_failed",
                        provider=self.settings.llm_provider,
                        model=self.settings.llm_model,
                        prompt_version=self.settings.prompt_version,
                        schema_version=request.schema_name,
                        attempt=attempt_number,
                        elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                        status_code=error.status_code,
                        kind=error.kind,
                        retryable=error.retryable,
                        retry_after_s=error.retry_after_s or 0,
                        breaker="open" if opened else str(self.breaker.snapshot()["state"]),
                    )
                else:
                    self.breaker.record_success()
                    self.budget.record(response.cost_usd, reservation)
                    reservation_active = False
                    self.responses.append(response)
                    self.telemetry.event(
                        request_id,
                        "gateway",
                        "provider_attempt_completed",
                        provider=response.provider,
                        model=response.model,
                        prompt_version=self.settings.prompt_version,
                        schema_version=request.schema_name,
                        attempt=attempt_number,
                        elapsed_ms=round((time.monotonic() - started) * 1000, 2),
                        ttft_ms=response.ttft_ms or 0,
                        status_code=200,
                        input_tokens=response.input_tokens,
                        output_tokens=response.output_tokens,
                        cost_usd=response.cost_usd,
                        cached=False,
                        fallback=False,
                    )
                    return response
                finally:
                    if reservation_active:
                        self.budget.record_failed_call(reservation)
            finally:
                self._semaphore.release()

            if (
                last_error is None
                or not last_error.retryable
                or attempt >= self.settings.llm_max_attempts
            ):
                break
            with self._lock:
                total_calls = self._request_calls.get(request_id, 0)
            if total_calls >= self.settings.llm_max_calls_per_request:
                break
            backoff = min(
                self.settings.retry_max_delay_s,
                self.settings.retry_base_delay_s * (2 ** (attempt - 1)),
            )
            delay_s = max(backoff + random.uniform(0, backoff * 0.25), last_error.retry_after_s or 0)
            remaining_s = deadline - time.monotonic()
            if delay_s >= remaining_s:
                break
            self.telemetry.event(
                request_id,
                "gateway",
                "retry_scheduled",
                provider=self.settings.llm_provider,
                model=self.settings.llm_model,
                attempt=total_calls + 1,
                elapsed_ms=round(delay_s * 1000, 2),
                kind=last_error.kind,
                retry_after_s=last_error.retry_after_s or 0,
            )
            time.sleep(delay_s)

        if last_error is not None:
            raise last_error
        raise ProviderError(
            "deadline_exceeded",
            "Час на перевірку вичерпано. Спробуй ще раз.",
            retryable=True,
            status_code=504,
        )

    def _deadline_for(self, request_id: str) -> float:
        with self._lock:
            deadline = self._request_deadlines.get(request_id)
            if deadline is None:
                deadline = time.monotonic() + self.settings.llm_total_timeout_s
                self._request_deadlines[request_id] = deadline
                self._request_calls[request_id] = 0
            return deadline

    def _estimate_max_cost(self, text: str) -> float:
        prompt = render_analysis_messages(text, self.settings.prompt_version)
        input_bytes = sum(len(message["content"].encode("utf-8")) for message in prompt)
        estimated_input_tokens = int(input_bytes * 1.25 + 0.999)
        return (
            estimated_input_tokens * self.settings.llm_input_price_per_million
            + self.settings.prompt_max_tokens * self.settings.llm_output_price_per_million
        ) / 1_000_000

    def finish_request(self, request_id: str) -> None:
        with self._lock:
            self._request_deadlines.pop(request_id, None)
            self._request_calls.pop(request_id, None)

    @property
    def breaker_status(self) -> dict[str, str | int | None]:
        return self.breaker.snapshot()
