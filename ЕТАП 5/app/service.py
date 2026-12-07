import time
from datetime import datetime, timezone
from typing import Callable

from app.models import AnalysisRecord, AnalysisResponse
from app.orchestration import AnalysisOrchestrator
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
    ) -> None:
        self.orchestrator = orchestrator
        self.storage = storage
        self.provider_name = provider_name
        self.model_name = model_name
        self.telemetry = telemetry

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
            result = self.orchestrator.analyze(text, request_id)
        except ProviderError as error:
            self.telemetry.event(
                request_id,
                "service",
                "analysis_failed",
                kind=error.kind,
            )
            raise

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
            provider=self.provider_name,
            model=self.model_name,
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
