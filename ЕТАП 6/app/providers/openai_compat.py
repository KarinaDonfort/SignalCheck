import json
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.models import ProviderRequest, ProviderResponse, StructuredAnalysis
from app.prompting import render_analysis_messages
from app.providers.base import ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class OpenAICompatibleProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        schema = StructuredAnalysis.model_json_schema()
        payload = {
            "model": request.model,
            "messages": render_analysis_messages(
                request.text,
                self.settings.prompt_version,
            ),
            "temperature": self.settings.prompt_temperature,
            "max_tokens": self.settings.prompt_max_tokens,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "signalcheck_analysis",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        headers = {
            "Authorization": f"Bearer {self.settings.llm_api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.settings.llm_base_url.rstrip('/')}/chat/completions"

        started = time.monotonic()
        timeout = httpx.Timeout(
            timeout=request.timeout_s,
            connect=min(self.settings.llm_connect_timeout_s, request.timeout_s),
            read=min(self.settings.llm_read_idle_timeout_s, request.timeout_s),
            write=min(self.settings.llm_read_idle_timeout_s, request.timeout_s),
            pool=min(self.settings.llm_connect_timeout_s, request.timeout_s),
        )
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream("POST", url, headers=headers, json=payload) as response:
                    chunks: list[bytes] = []
                    first_byte_ms: float | None = None
                    for chunk in response.iter_bytes():
                        if first_byte_ms is None:
                            first_byte_ms = round((time.monotonic() - started) * 1000, 2)
                        if (
                            request.deadline_monotonic is not None
                            and time.monotonic() >= request.deadline_monotonic
                        ):
                            raise ProviderError(
                                "timeout",
                                "Час на перевірку вичерпано",
                                retryable=True,
                                status_code=504,
                            )
                        chunks.append(chunk)
                    status_code = response.status_code
                    retry_after_s = self._retry_after(response.headers.get("Retry-After"))
                    response_body = b"".join(chunks)
        except ProviderError:
            raise
        except httpx.TimeoutException as error:
            raise ProviderError(
                "timeout",
                "Час очікування провайдера вичерпано",
                retryable=True,
                status_code=504,
            ) from error
        except httpx.HTTPError as error:
            raise ProviderError(
                "unavailable",
                "Провайдер тимчасово недоступний",
                retryable=True,
                status_code=503,
            ) from error

        if status_code == 401 or status_code == 403:
            raise ProviderError("auth", "Помилка автентифікації провайдера", retryable=False, status_code=502)
        if status_code == 429:
            raise ProviderError(
                "rate_limit",
                "Забагато запитів; спробуй пізніше",
                retryable=True,
                status_code=429,
                retry_after_s=retry_after_s,
            )
        if status_code >= 500:
            raise ProviderError(
                "unavailable",
                "Провайдер тимчасово недоступний",
                retryable=True,
                status_code=503,
                retry_after_s=retry_after_s,
            )
        if status_code >= 400:
            raise ProviderError(
                "provider_bad_request",
                "Провайдер відхилив запит",
                retryable=False,
                status_code=502,
            )

        try:
            body = json.loads(response_body)
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError, UnicodeDecodeError) as error:
            raise ProviderError(
                "invalid_output",
                "Провайдер повернув неочікувану структуру відповіді",
                retryable=False,
                status_code=502,
            ) from error

        usage = body.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        cost_usd = (
            input_tokens * self.settings.llm_input_price_per_million
            + output_tokens * self.settings.llm_output_price_per_million
        ) / 1_000_000
        self.telemetry.event(
            request.request_id,
            "provider",
            "generation_completed",
            provider="openai-compatible",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            ttft_ms=first_byte_ms,
        )
        return ProviderResponse(
            output=content if isinstance(content, str) else str(content),
            provider="openai-compatible",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
        )

    @staticmethod
    def _retry_after(value: str | None) -> int | None:
        if not value:
            return None
        try:
            return max(0, int(value))
        except ValueError:
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                return max(
                    0,
                    int((retry_at - datetime.now(timezone.utc)).total_seconds() + 0.999),
                )
            except (TypeError, ValueError, OverflowError):
                return None
