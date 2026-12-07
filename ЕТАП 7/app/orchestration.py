from pydantic import ValidationError

from app.baseline import reconcile_analysis
from app.gateway import LLMGateway
from app.models import AnalysisProvenance, AnalysisResponse, StructuredAnalysis
from app.providers.base import ProviderError
from app.telemetry import Telemetry
from app.validation import InvalidModelOutput, parse_structured_analysis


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
        structured = None
        retry_reason = ""
        for attempt in range(2):
            if attempt == 1:
                provider_response = self.gateway.generate(
                    f"{text}\n\nПОВТОРНИЙ ЗАПИТ: виправ попередню відповідь. Причина: {retry_reason}",
                    request_id,
                )
            try:
                candidate = parse_structured_analysis(provider_response.output)
                retry_reason = self._validate_domain(candidate, text)
                if retry_reason:
                    if attempt == 0:
                        continue
                    raise ProviderError(
                        "invalid_output",
                        retry_reason,
                        retryable=False,
                        status_code=502,
                    )
                structured = reconcile_analysis(text, candidate)
                break
            except (ValidationError, InvalidModelOutput) as error:
                retry_reason = "Не вдалося перевірити структуру відповіді"
                if attempt == 0:
                    continue
                self.telemetry.event(
                    request_id,
                    "orchestration",
                    "result_rejected",
                    kind="invalid_output",
                )
                raise ProviderError(
                    "invalid_output",
                    retry_reason,
                    retryable=False,
                    status_code=502,
                ) from error

        if structured is None:
            raise ProviderError(
                "invalid_output",
                retry_reason or "Відповідь моделі невалідна",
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
            provenance=AnalysisProvenance(
                method="provider_reconciled_with_local_rules",
                provider=provider_response.provider,
                model=provider_response.model,
                provider_kind=(
                    provider_response.provider
                    if provider_response.provider in {"mock", "recorded"}
                    else "main"
                ),
            ),
        )

    def _validate_domain(
        self,
        structured: StructuredAnalysis,
        original_text: str,
    ) -> str:
        if any(indicator.evidence not in original_text for indicator in structured.indicators):
            return "Відповідь містить цитату, якої немає у вхідному тексті"
        if structured.insufficient_data and not structured.missing_data:
            return "Для insufficient_data=true потрібно перелічити missing_data"
        if not structured.insufficient_data and structured.missing_data:
            return "missing_data має бути порожнім, коли insufficient_data=false"
        return ""
