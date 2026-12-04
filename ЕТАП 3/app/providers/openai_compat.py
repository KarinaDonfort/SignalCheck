import httpx

from app.models import ProviderRequest, ProviderResponse, StructuredAnalysis
from app.prompting import render_analysis_prompt
from app.providers.base import ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class OpenAICompatibleProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        prompt = render_analysis_prompt(request.text, self.settings.prompt_version)
        schema = StructuredAnalysis.model_json_schema()
        payload = {
            "model": request.model,
            "messages": [{"role": "user", "content": prompt}],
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

        try:
            with httpx.Client(timeout=request.timeout_s) as client:
                response = client.post(url, headers=headers, json=payload)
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

        if response.status_code == 401:
            raise ProviderError("auth", "Помилка автентифікації провайдера", retryable=False, status_code=502)
        if response.status_code == 429:
            raise ProviderError("rate_limit", "Забагато запитів; спробуй пізніше", retryable=True, status_code=429)
        if response.status_code >= 500:
            raise ProviderError("unavailable", "Провайдер тимчасово недоступний", retryable=True, status_code=503)
        if response.status_code >= 400:
            if payload["response_format"]["type"] == "json_schema":
                payload["response_format"] = {"type": "json_object"}
                try:
                    with httpx.Client(timeout=request.timeout_s) as client:
                        response = client.post(url, headers=headers, json=payload)
                except httpx.HTTPError as error:
                    raise ProviderError(
                        "unavailable",
                        "Провайдер тимчасово недоступний",
                        retryable=True,
                        status_code=503,
                    ) from error
        if response.status_code >= 400:
            raise ProviderError("bad_request", "Провайдер відхилив запит", retryable=False, status_code=502)

        try:
            body = response.json()
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise ProviderError(
                "invalid_output",
                "Провайдер повернув неочікувану структуру відповіді",
                retryable=False,
                status_code=502,
            ) from error

        usage = body.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        self.telemetry.event(
            request.request_id,
            "provider",
            "generation_completed",
            provider="openai-compatible",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
        return ProviderResponse(
            output=content if isinstance(content, str) else str(content),
            provider="openai-compatible",
            model=request.model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )
