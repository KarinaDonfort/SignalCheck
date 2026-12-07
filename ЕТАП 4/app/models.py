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


class AnalysisInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=12, max_length=5000)

    @field_validator("text")
    @classmethod
    def require_nonblank_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Встав текст повідомлення")
        return value.strip()


class AdviceSearchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=500)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) < 3:
            raise ValueError("Запит має містити щонайменше 3 символи")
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


class Indicator(BaseModel):
    category: SignalCategory
    label: str = Field(min_length=1, max_length=120)
    evidence: str = Field(min_length=1, max_length=500)
    weight: int = Field(ge=0, le=5)


class StructuredAnalysis(BaseModel):
    model_config = ConfigDict(extra="forbid")

    risk_level: RiskLevel
    risk_label: str = Field(min_length=1, max_length=120)
    score: int = Field(ge=0, le=100)
    indicators: list[Indicator]
    next_steps: list[str]
    disclaimer: str = Field(min_length=1, max_length=500)
    insufficient_data: bool
    missing_data: list[str]


class AnalysisResponse(StructuredAnalysis):
    request_id: str


class ErrorDetails(BaseModel):
    kind: str
    message: str
    retryable: bool
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetails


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


class ProviderResponse(BaseModel):
    output: str
    provider: str
    model: str
    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0, ge=0)


class AnalysisRecord(BaseModel):
    request_id: str
    created_at: datetime
    risk_level: RiskLevel
    indicator_count: int = Field(ge=0)
    provider: str
    model: str
    latency_ms: float = Field(ge=0)
