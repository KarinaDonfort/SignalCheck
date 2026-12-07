import time
from datetime import datetime, timezone
from typing import Callable

from app.models import AnalysisRecord, AnalysisResponse
from app.orchestration import AnalysisOrchestrator
from app.baseline import analyze_text
from app.providers.base import ProviderError
from app.storage import AnalysisStorage
from app.telemetry import Telemetry


class AnalysisCancelledError(RuntimeError):
    pass


class AnalysisService:
    def __init__(
        self,
        orchestrator: AnalysisOrchestrator,
        storage: AnalysisStorage,
        provider_name: str,
        model_name: str,
        telemetry: Telemetry,
        ai_enabled: bool = True,
    ) -> None:
        self.orchestrator = orchestrator
        self.storage = storage
        self.provider_name = provider_name
        self.model_name = model_name
        self.telemetry = telemetry
        self.ai_enabled = ai_enabled

    def analyze(
        self,
        text: str,
        request_id: str,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AnalysisResponse:
        started = time.perf_counter()
        self.telemetry.event(
            request_id,
            "service",
            "analysis_started",
        )
        try:
            if not self.ai_enabled:
                result = self._local_fallback(text, request_id, "ai_disabled")
            else:
                result = self.orchestrator.analyze(text, request_id)
        except ProviderError as error:
            self.telemetry.event(
                request_id,
                "service",
                "analysis_degraded",
                kind=error.kind,
                fallback=True,
                provider_kind="degraded",
            )
            result = self._local_fallback(text, request_id, error.kind)
        finally:
            self.orchestrator.gateway.finish_request(request_id)

        if is_cancelled and is_cancelled():
            self.telemetry.event(
                request_id,
                "service",
                "analysis_cancelled",
            )
            raise AnalysisCancelledError("Скасування запиту підтверджено")

        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        record = AnalysisRecord(
            request_id=request_id,
            created_at=datetime.now(timezone.utc),
            risk_level=result.risk_level,
            indicator_count=len(result.indicators),
            provider=result.provenance.provider,
            model=result.provenance.model,
            latency_ms=latency_ms,
        )
        self.storage.save(record)
        self.telemetry.event(
            request_id,
            "storage",
            "analysis_metadata_saved",
            indicator_count=record.indicator_count,
        )
        self.telemetry.event(
            request_id,
            "service",
            "analysis_completed",
            risk_level=result.risk_level,
            latency_ms=latency_ms,
        )
        return result

    def _local_fallback(
        self,
        text: str,
        request_id: str,
        cause: str,
    ) -> AnalysisResponse:
        baseline = analyze_text(text)
        self.telemetry.event(
            request_id,
            "fallback",
            "local_rules_selected",
            stage="local_baseline",
            kind=cause,
            fallback=True,
            provider_kind="degraded",
        )
        return AnalysisResponse(
            **baseline.model_dump(),
            request_id=request_id,
            provenance={
                "method": "local_rules",
                "provider": "local",
                "model": "signalcheck-baseline-v1",
                "provider_kind": "degraded",
            },
        )
