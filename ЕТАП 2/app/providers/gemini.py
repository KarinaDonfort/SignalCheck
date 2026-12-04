from app.models import ProviderRequest, ProviderResponse
from app.providers.base import ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class GeminiProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.telemetry.event(
            request.request_id,
            "provider",
            "generation_not_implemented",
            provider="gemini",
            model=request.model,
        )
        raise ProviderError(
            "not_implemented",
            "Провайдер Gemini ще не підключений у цьому етапі",
            retryable=False,
            status_code=503,
        )
