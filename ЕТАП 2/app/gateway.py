import time

from app.models import ProviderRequest, ProviderResponse
from app.providers.base import Provider, ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class LLMGateway:
    def __init__(
        self,
        provider: Provider,
        settings: Settings,
        telemetry: Telemetry,
    ) -> None:
        self.provider = provider
        self.settings = settings
        self.telemetry = telemetry

    def generate(self, text: str, request_id: str) -> ProviderResponse:
        request = ProviderRequest(
            request_id=request_id,
            text=text,
            model=self.settings.llm_model,
            timeout_s=self.settings.llm_timeout_s,
        )
        started = time.perf_counter()
        self.telemetry.event(
            request_id,
            "gateway",
            "provider_call_started",
            provider=self.settings.llm_provider,
            model=self.settings.llm_model,
        )
        try:
            response = self.provider.generate(request)
        except ProviderError as error:
            self.telemetry.event(
                request_id,
                "gateway",
                "provider_call_failed",
                kind=error.kind,
            )
            raise

        self.telemetry.event(
            request_id,
            "gateway",
            "provider_call_completed",
            provider=response.provider,
            model=response.model,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return response
