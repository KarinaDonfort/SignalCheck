from pydantic import ValidationError

from app.gateway import LLMGateway
from app.models import AnalysisResponse, StructuredAnalysis
from app.providers.base import ProviderError
from app.telemetry import Telemetry


class AnalysisOrchestrator:
    def __init__(self, gateway: LLMGateway, telemetry: Telemetry) -> None:
        self.gateway = gateway
        self.telemetry = telemetry

    def analyze(self, text: str, request_id: str) -> AnalysisResponse:
        self.telemetry.event(
            request_id,
            "orchestration",
            "analysis_started",
        )
        provider_response = self.gateway.generate(text, request_id)
        try:
            structured = StructuredAnalysis.model_validate_json(
                provider_response.output
            )
        except ValidationError as error:
            self.telemetry.event(
                request_id,
                "orchestration",
                "result_rejected",
                kind="invalid_output",
            )
            raise ProviderError(
                "invalid_output",
                "Не вдалося перевірити структуру відповіді",
                retryable=False,
                status_code=502,
            ) from error

        if any(indicator.evidence not in text for indicator in structured.indicators):
            self.telemetry.event(
                request_id,
                "orchestration",
                "result_rejected",
                kind="invalid_evidence",
            )
            raise ProviderError(
                "invalid_output",
                "Відповідь містить цитату, якої немає у вхідному тексті",
                retryable=False,
                status_code=502,
            )

        self.telemetry.event(
            request_id,
            "orchestration",
            "result_validated",
            indicator_count=len(structured.indicators),
        )
        return AnalysisResponse(
            **structured.model_dump(),
            request_id=request_id,
        )
