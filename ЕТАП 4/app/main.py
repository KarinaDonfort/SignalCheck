import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.advice import (
    EMBEDDING_MODEL,
    AdviceSearchError,
    AdviceSearchService,
)
from app.baseline import analyze_text
from app.budget import DailyBudget
from app.gateway import LLMGateway
from app.models import (
    AnalysisInput,
    AnalysisResponse,
    AdviceSearchInput,
    AdviceSearchResponse,
    AdviceSearchResult,
    ErrorDetails,
    ErrorEnvelope,
    HealthResponse,
)
from app.orchestration import AnalysisOrchestrator
from app.providers.base import Provider, ProviderError
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.openai_compat import OpenAICompatibleProvider
from app.providers.recorded import RecordedProvider
from app.service import AnalysisService
from app.settings import Settings
from app.storage import AnalysisStorage, SQLiteStorage, StorageError
from app.telemetry import Telemetry, configure_logging

INDEX_PAGE = Path(__file__).parent / "templates" / "index.html"
AnalyzeRequest = AnalysisInput


def analyze(request: AnalyzeRequest) -> dict:
    return analyze_text(request.text).model_dump()


def _error_response(
    request: Request,
    *,
    kind: str,
    message: str,
    retryable: bool,
    status_code: int,
) -> JSONResponse:
    payload = ErrorEnvelope(
        error=ErrorDetails(
            kind=kind,
            message=message,
            retryable=retryable,
            request_id=request.state.request_id,
        )
    )
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
    )


def page() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


def create_app(
    settings: Settings | None = None,
    storage: AnalysisStorage | None = None,
    provider: Provider | None = None,
    advice_search: AdviceSearchService | None = None,
) -> FastAPI:
    app_settings = settings or Settings.from_env()
    telemetry = Telemetry(configure_logging(app_settings.log_file))
    selected_storage = storage or SQLiteStorage(app_settings.db_path)
    if provider is None:
        if app_settings.llm_provider == "mock":
            selected_provider: Provider = MockProvider(app_settings, telemetry)
        elif app_settings.llm_provider == "recorded":
            selected_provider = RecordedProvider(app_settings, telemetry)
        elif app_settings.llm_provider in {"gemini", "openai"}:
            selected_provider = OpenAICompatibleProvider(app_settings, telemetry)
        else:
            selected_provider = GeminiProvider(app_settings, telemetry)
    else:
        selected_provider = provider

    budget = DailyBudget(
        app_settings.budget_daily_usd,
        app_settings.budget_max_calls,
    )
    gateway = LLMGateway(selected_provider, app_settings, telemetry, budget)
    orchestrator = AnalysisOrchestrator(gateway, telemetry)
    service = AnalysisService(
        orchestrator,
        selected_storage,
        app_settings.llm_provider,
        app_settings.llm_model,
        telemetry,
    )
    selected_advice_search = advice_search or AdviceSearchService()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        selected_storage.initialize()
        yield

    application = FastAPI(
        title="SignalCheck",
        version=app_settings.app_version,
        lifespan=lifespan,
    )
    application.state.settings = app_settings
    application.state.storage = selected_storage
    application.state.provider = selected_provider
    application.state.service = service
    application.state.telemetry = telemetry
    application.state.advice_search = selected_advice_search
    application.state.started_at = time.monotonic()

    @application.middleware("http")
    async def add_request_id(request: Request, call_next):
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        telemetry.event(
            request_id,
            "controller",
            "request_started",
            method=request.method,
            path=request.url.path,
        )
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        telemetry.event(
            request_id,
            "controller",
            "request_completed",
            status_code=response.status_code,
        )
        return response

    @application.exception_handler(RequestValidationError)
    async def request_validation_error(
        request: Request,
        _: RequestValidationError,
    ) -> JSONResponse:
        is_advice_search = request.url.path == "/api/advice/search"
        return _error_response(
            request,
            kind="validation_error",
            message=(
                "Запит для пошуку має містити від 3 до 500 символів."
                if is_advice_search
                else "Перевір текст: потрібно від 12 до 5 000 символів."
            ),
            retryable=False,
            status_code=422,
        )

    @application.exception_handler(AdviceSearchError)
    async def advice_search_error(
        request: Request,
        error: AdviceSearchError,
    ) -> JSONResponse:
        telemetry.event(
            request.state.request_id,
            "advice_search",
            "search_failed",
            error_type=type(error).__name__,
        )
        return _error_response(
            request,
            kind="advice_unavailable",
            message=str(error),
            retryable=True,
            status_code=503,
        )

    @application.exception_handler(ProviderError)
    async def provider_error(request: Request, error: ProviderError) -> JSONResponse:
        return _error_response(
            request,
            kind=error.kind,
            message=error.message,
            retryable=error.retryable,
            status_code=error.status_code,
        )

    @application.exception_handler(StorageError)
    async def storage_error(request: Request, error: StorageError) -> JSONResponse:
        telemetry.event(
            request.state.request_id,
            "storage",
            "operation_failed",
            error_type=type(error).__name__,
        )
        return _error_response(
            request,
            kind="storage_unavailable",
            message=str(error),
            retryable=True,
            status_code=503,
        )

    @application.exception_handler(StarletteHTTPException)
    async def http_error(
        request: Request,
        error: StarletteHTTPException,
    ) -> JSONResponse:
        messages = {
            400: ("bad_request", "Некоректний запит"),
            404: ("not_found", "Маршрут не знайдено"),
            405: ("method_not_allowed", "Метод запиту не підтримується"),
            409: ("conflict", "Запит конфліктує з поточним станом"),
        }
        kind, message = messages.get(
            error.status_code,
            ("http_error", "Запит не може бути виконаний"),
        )
        return _error_response(
            request,
            kind=kind,
            message=message,
            retryable=False,
            status_code=error.status_code,
        )

    @application.exception_handler(Exception)
    async def unexpected_error(request: Request, error: Exception) -> JSONResponse:
        telemetry.event(
            request.state.request_id,
            "controller",
            "unhandled_error",
            exception_type=type(error).__name__,
        )
        return _error_response(
            request,
            kind="internal_error",
            message="Не вдалося виконати запит. Спробуй пізніше.",
            retryable=True,
            status_code=500,
        )

    @application.get("/", response_class=HTMLResponse)
    def homepage() -> str:
        return page()

    def health_payload() -> HealthResponse:
        storage_ready = selected_storage.is_ready()
        return HealthResponse(
            status="ok" if storage_ready else "degraded",
            version=app_settings.app_version,
            provider=app_settings.llm_provider,
            model=app_settings.llm_model,
            mode=app_settings.mode,
            storage="ok" if storage_ready else "unavailable",
            extra={"index": "loaded" if selected_advice_search.is_loaded else "not_loaded"},
            uptime_s=max(0, int(time.monotonic() - application.state.started_at)),
        )

    @application.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return health_payload()

    @application.get(
        "/api/ready",
        response_model=HealthResponse,
        responses={503: {"model": ErrorEnvelope}},
    )
    def readiness(request: Request) -> HealthResponse:
        result = health_payload()
        if result.storage != "ok":
            raise StorageError("Сховище недоступне")
        return result

    @application.post(
        "/api/analyze",
        response_model=AnalysisResponse,
        responses={
            422: {"model": ErrorEnvelope},
            429: {"model": ErrorEnvelope},
            502: {"model": ErrorEnvelope},
            503: {"model": ErrorEnvelope},
            504: {"model": ErrorEnvelope},
        },
    )
    def api_analyze(request: Request, payload: AnalysisInput) -> AnalysisResponse:
        return service.analyze(
            payload.text,
            request_id=request.state.request_id,
        )

    @application.post(
        "/api/analyze/baseline",
        response_model=AnalysisResponse,
        responses={422: {"model": ErrorEnvelope}},
    )
    def api_analyze_baseline(
        request: Request,
        payload: AnalysisInput,
    ) -> AnalysisResponse:
        result = analyze_text(payload.text)
        return AnalysisResponse(
            **result.model_dump(),
            request_id=request.state.request_id,
        )

    @application.post(
        "/api/advice/search",
        response_model=AdviceSearchResponse,
        responses={
            422: {"model": ErrorEnvelope},
            503: {"model": ErrorEnvelope},
        },
    )
    def api_advice_search(
        request: Request,
        payload: AdviceSearchInput,
    ) -> AdviceSearchResponse:
        results = selected_advice_search.search(payload.query)
        telemetry.event(
            request.state.request_id,
            "advice_search",
            "search_completed",
            result_count=len(results),
        )
        return AdviceSearchResponse(
            model=EMBEDDING_MODEL,
            results=[
                AdviceSearchResult.model_validate(result.model_dump(mode="json"))
                for result in results
            ],
        )

    return application


app = create_app()
