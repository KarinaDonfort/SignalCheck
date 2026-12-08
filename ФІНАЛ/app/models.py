from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


SignalCategory = Literal[
    "urgency",
    "payment",
    "credentials",
    "off_platform",
    "too_good",
]
RiskLevel = Literal["low", "medium", "high"]

ANALYSIS_TEXT_MIN_LENGTH = 12
ANALYSIS_TEXT_MAX_LENGTH = 5000
ADVICE_QUERY_MIN_LENGTH = 3
ADVICE_QUERY_MAX_LENGTH = 500


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(
        min_length=ANALYSIS_TEXT_MIN_LENGTH,
        max_length=ANALYSIS_TEXT_MAX_LENGTH,
    )

    @field_validator("text")
    @classmethod
    def require_nonblank_text(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < ANALYSIS_TEXT_MIN_LENGTH:
            raise ValueError(
                f"Введи щонайменше {ANALYSIS_TEXT_MIN_LENGTH} символів."
            )
        if any(ord(char) < 32 and char not in {"\n", "\r", "\t"} for char in normalized):
            raise ValueError("Видали приховані керівні символи.")
        return normalized


class AdviceSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(
        min_length=ADVICE_QUERY_MIN_LENGTH,
        max_length=ADVICE_QUERY_MAX_LENGTH,
    )

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < ADVICE_QUERY_MIN_LENGTH:
            raise ValueError(
                f"Запит має містити щонайменше {ADVICE_QUERY_MIN_LENGTH} символи."
            )
        return normalized


class AdviceSearchResult(BaseModel):
    id: str
    title: str
    summary: str
    source_name: str
    source_url: str


class AdviceSearchResponse(BaseModel):
    model: str
    results: list[AdviceSearchResult]
    cached: bool = False


class Indicator(BaseModel):
    category: SignalCategory
    label: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=500)
    weight: int = Field(ge=0, le=5)


class StructuredAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    risk_level: RiskLevel
    risk_label: str = Field(min_length=1, max_length=120)
    score: int = Field(ge=0, le=100)
    indicators: list[Indicator]
    next_steps: list[str]
    disclaimer: str = Field(min_length=1, max_length=500)
    insufficient_data: bool
    missing_data: list[str]


class AnalysisProvenance(BaseModel):
    method: Literal["local_rules", "provider_reconciled_with_local_rules"]
    provider: str = Field(min_length=1, max_length=80)
    model: str = Field(min_length=1, max_length=120)
    provider_kind: Literal["main", "fallback", "cache", "degraded", "mock", "recorded"] = "main"


class AnalysisResponse(StructuredAnalysis):
    request_id: str
    provenance: AnalysisProvenance


class ErrorDetails(BaseModel):
    kind: str
    message: str
    retryable: bool
    request_id: str
    fields: dict[str, list[str]] = Field(default_factory=dict)
    retry_after_s: int | None = Field(default=None, ge=0)


class ErrorEnvelope(BaseModel):
    error: ErrorDetails


AnalysisJobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class AnalysisJobEvent(BaseModel):
    sequence: int = Field(ge=1)
    status: AnalysisJobStatus
    message: str = Field(min_length=1, max_length=240)
    occurred_at: datetime
    error: ErrorDetails | None = None


class AnalysisJobResponse(BaseModel):
    id: str
    status: AnalysisJobStatus
    request_id: str
    created_at: datetime
    updated_at: datetime
    result: AnalysisResponse | None = None
    error: ErrorDetails | None = None
    cancellation_requested: bool = False


class InputLimits(BaseModel):
    min_length: int = Field(ge=0)
    max_length: int = Field(gt=0)


class UIConfigResponse(BaseModel):
    analysis_text: InputLimits
    advice_query: InputLimits


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    version: str
    provider: str
    model: str
    mode: Literal["mock", "real"]
    storage: Literal["ok", "unavailable"]
    extra: dict[str, str]
    uptime_s: int = Field(ge=0)


class ProviderRequest(BaseModel):
    request_id: str
    text: str
    model: str
    timeout_s: float = Field(gt=0)
    schema_name: str = "signalcheck_analysis_v1"
    attempt: int = Field(default=1, ge=1)
    deadline_monotonic: float | None = None


class ProviderResponse(BaseModel):
    output: str
    provider: str
    model: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0, ge=0)
    ttft_ms: float | None = Field(default=None, ge=0)


class AnalysisRecord(BaseModel):
    request_id: str
    created_at: datetime
    risk_level: RiskLevel
    indicator_count: int = Field(ge=0)
    provider: str
    model: str
    latency_ms: float = Field(ge=0)
