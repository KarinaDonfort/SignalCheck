from app.models import ProviderRequest, ProviderResponse
from app.providers.openai_compat import OpenAICompatibleProvider
from app.providers.base import ProviderError
from app.settings import Settings
from app.telemetry import Telemetry


class GeminiProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        provider = OpenAICompatibleProvider(self.settings, self.telemetry)
        return provider.generate(request)
