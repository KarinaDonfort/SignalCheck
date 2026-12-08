import asyncio
import hmac
import json
import secrets
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.advice import (
    EMBEDDING_MODEL,
    AdviceSearchError,
    AdviceSearchService,
)
from app.baseline import analyze_text
from app.budget import DailyBudget
from app.error_catalog import ERROR_CATALOG
from app.gateway import LLMGateway
from app.jobs import (
    AnalysisJobs,
    JobCapacityError,
    IdempotencyConflict,
    JobNotCancellable,
    JobNotFound,
)
from app.models import (
    AnalysisJobResponse,
    AnalysisInput,
    AnalysisProvenance,
    AnalysisResponse,
    AdviceSearchInput,
    AdviceSearchResponse,
    AdviceSearchResult,
    ErrorDetails,
    ErrorEnvelope,
    HealthResponse,
    InputLimits,
    UIConfigResponse,
)
from app.orchestration import AnalysisOrchestrator
from app.providers.base import Provider, ProviderError
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.openai_compat import OpenAICompatibleProvider
from app.providers.recorded import RecordedProvider
from app.service import AnalysisCancelledError, AnalysisService
from app.resilience import CircuitBreaker, CircuitOpenError, SlidingWindowRateLimiter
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
    fields: dict[str, list[str]] | None = None,
    retry_after_s: int | None = None,
) -> JSONResponse:
    if kind not in ERROR_CATALOG:
        kind = "internal"
        message = ERROR_CATALOG[kind].message
        retry_after_s = None
    definition = ERROR_CATALOG[kind]
    retryable = definition.retryable
    if kind != "http_error":
        status_code = definition.status_code
    payload = ErrorEnvelope(
        error=ErrorDetails(
            kind=kind,
            message=message,
            retryable=retryable,
            request_id=request.state.request_id,
            fields=fields or {},
            retry_after_s=retry_after_s,
        )
    )
    headers = {"Retry-After": str(retry_after_s)} if retry_after_s is not None else None
    return JSONResponse(
        status_code=status_code,
        content=payload.model_dump(mode="json"),
        headers=headers,
    )


def _safe_stack(error: Exception) -> str:
    frames = traceback.extract_tb(error.__traceback__)
    return " > ".join(
        f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
        for frame in frames[-12:]
    )


def page() -> str:
    return INDEX_PAGE.read_text(encoding="utf-8")


def _input_limits(model: type, field_name: str) -> InputLimits:
    field_schema = model.model_json_schema()["properties"][field_name]
    return InputLimits(
        min_length=field_schema.get("minLength", 0),
        max_length=field_schema["maxLength"],
    )


def create_app(
    settings: Settings | None = None,
    storage: AnalysisStorage | None = None,
    provider: Provider | None = None,
    advice_search: AdviceSearchService | None = None,
) -> FastAPI:
    app_settings = settings or Settings.from_env()
    telemetry = Telemetry(
        configure_logging(app_settings.log_file, app_settings.log_level)
    )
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
        app_settings.ai_enabled,
    )
    selected_advice_search = advice_search or AdviceSearchService(
        cache_ttl_s=app_settings.advice_cache_ttl_s
    )
    provider_breaker = gateway.breaker
    advice_breaker = CircuitBreaker(
        "advice_search",
        app_settings.breaker_failure_threshold,
        app_settings.breaker_recovery_timeout_s,
    )
    client_rate_limiter = SlidingWindowRateLimiter(
        app_settings.client_rate_limit,
        app_settings.client_rate_window_s,
    )
    jobs = AnalysisJobs()
    executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="signalcheck-job")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        selected_storage.initialize()
        application.state.ready = True
        try:
            yield
        finally:
            application.state.ready = False
            executor.shutdown(wait=True)

    application = FastAPI(
        title="SignalCheck",
        version=app_settings.app_version,
        lifespan=lifespan,
        docs_url="/docs" if app_settings.docs_enabled else None,
        redoc_url="/redoc" if app_settings.docs_enabled else None,
        openapi_url="/openapi.json" if app_settings.docs_enabled else None,
    )
    if app_settings.cors_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=list(app_settings.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["Content-Type", "Idempotency-Key", "X-Demo-Token", "Authorization"],
        )
    application.state.settings = app_settings
    application.state.storage = selected_storage
    application.state.provider = selected_provider
    application.state.service = service
    application.state.telemetry = telemetry
    application.state.advice_search = selected_advice_search
    application.state.provider_breaker = provider_breaker
    application.state.advice_breaker = advice_breaker
    application.state.client_rate_limiter = client_rate_limiter
    application.state.jobs = jobs
    application.state.started_at = time.monotonic()
    application.state.ready = False

    def demo_access_granted(request: Request) -> bool:
        if app_settings.app_env != "production" or not app_settings.demo_token:
            return True
        supplied = request.headers.get("X-Demo-Token", "")
        authorization = request.headers.get("Authorization", "")
        if authorization.lower().startswith("bearer "):
            supplied = authorization[7:].strip()
        return bool(supplied) and hmac.compare_digest(
            supplied,
            app_settings.demo_token,
        )

    @application.middleware("http")
    async def add_request_id(request: Request, call_next):
        request_id = uuid.uuid4().hex
        request.state.request_id = request_id
        path_parts = request.url.path.strip("/").split("/")
        if len(path_parts) >= 3 and path_parts[:2] == ["api", "jobs"]:
            suffix = "/" + "/".join(path_parts[3:]) if len(path_parts) > 3 else ""
            logged_path = f"/api/jobs/{{job_id}}{suffix}"
        else:
            logged_path = request.url.path
        telemetry.event(
            request_id,
            "controller",
            "request_started",
            method=request.method,
            path=logged_path,
        )
        protected = (
            request.url.path in {
                "/api/analyze",
                "/api/jobs",
                "/api/advice/search",
            }
            or request.url.path.startswith("/api/jobs/")
        )
        if request.method in {"POST", "GET"} and protected and not demo_access_granted(request):
            telemetry.event(
                request_id,
                "access",
                "demo_access_rejected",
                kind="unauthorized",
            )
            response = _error_response(
                request,
                kind="unauthorized",
                message="Потрібен код доступу демонстрації.",
                retryable=False,
                status_code=401,
            )
            response.headers["X-Request-ID"] = request_id
            return response
        limited_paths = {
            "/api/analyze",
            "/api/jobs",
            "/api/advice/search",
        }
        if request.method == "POST" and request.url.path in limited_paths:
            client_key = request.client.host if request.client else "unknown"
            decision = client_rate_limiter.check(client_key)
            if not decision.allowed:
                telemetry.event(
                    request_id,
                    "rate_limit",
                    "client_limit_rejected",
                    kind="client_rate_limit",
                    retry_after_s=decision.retry_after_s,
                )
                response = _error_response(
                    request,
                    kind="client_rate_limit",
                    message="Забагато запитів. Спробуй пізніше.",
                    retryable=True,
                    status_code=429,
                    retry_after_s=decision.retry_after_s,
                )
                response.headers["X-Request-ID"] = request_id
                return response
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
        error: RequestValidationError,
    ) -> JSONResponse:
        field_errors: dict[str, list[str]] = {}
        analysis_limits = _input_limits(AnalysisInput, "text")
        advice_limits = _input_limits(AdviceSearchInput, "query")
        for item in error.errors():
            location = item.get("loc", ())
            field_name = str(location[-1]) if location else "request"
            error_type = item.get("type")
            if field_name == "text":
                if error_type in {"string_too_short", "value_error"}:
                    message = f"Введи щонайменше {analysis_limits.min_length} символів."
                elif error_type == "string_too_long":
                    message = f"Скороти текст до {analysis_limits.max_length} символів."
                elif error_type == "missing":
                    message = "Встав текст повідомлення."
                else:
                    message = "Перевір текст повідомлення."
            elif field_name == "query":
                if error_type in {"string_too_short", "value_error"}:
                    message = f"Введи щонайменше {advice_limits.min_length} символи."
                elif error_type == "string_too_long":
                    message = f"Скороти запит до {advice_limits.max_length} символів."
                elif error_type == "missing":
                    message = "Введи запит для пошуку поради."
                else:
                    message = "Перевір запит для пошуку поради."
            elif field_name.lower() == "idempotency-key":
                message = "Онови сторінку та повтори запит."
            else:
                field_name = "request"
                message = "Перевір формат запиту."
            field_errors.setdefault(field_name, [])
            if message not in field_errors[field_name]:
                field_errors[field_name].append(message)
        return _error_response(
            request,
            kind="validation_error",
            message="Перевір поля вводу.",
            retryable=False,
            status_code=422,
            fields=field_errors,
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
            kind=error.kind,
            message="Пошук порад тимчасово недоступний.",
            retryable=error.kind
            in {"unavailable", "advice_unavailable", "timeout", "circuit_open"},
            status_code=502 if error.kind == "invalid_output" else 503,
            retry_after_s=getattr(error, "retry_after_s", None),
        )

    @application.exception_handler(ProviderError)
    async def provider_error(request: Request, error: ProviderError) -> JSONResponse:
        return _error_response(
            request,
            kind=error.kind,
            message=error.message,
            retryable=error.retryable,
            status_code=error.status_code,
            retry_after_s=error.retry_after_s,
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
            message="Сховище тимчасово недоступне.",
            retryable=True,
            status_code=503,
        )

    @application.exception_handler(IdempotencyConflict)
    async def idempotency_conflict(
        request: Request,
        error: IdempotencyConflict,
    ) -> JSONResponse:
        return _error_response(
            request,
            kind="idempotency_conflict",
            message=str(error),
            retryable=False,
            status_code=409,
        )

    @application.exception_handler(JobCapacityError)
    async def job_capacity_error(
        request: Request,
        error: JobCapacityError,
    ) -> JSONResponse:
        return _error_response(
            request,
            kind="job_capacity",
            message=str(error),
            retryable=True,
            status_code=503,
        )

    @application.exception_handler(JobNotFound)
    async def job_not_found(request: Request, error: JobNotFound) -> JSONResponse:
        return _error_response(
            request,
            kind="not_found",
            message=str(error),
            retryable=False,
            status_code=404,
        )

    @application.exception_handler(JobNotCancellable)
    async def job_not_cancellable(
        request: Request,
        error: JobNotCancellable,
    ) -> JSONResponse:
        return _error_response(
            request,
            kind="conflict",
            message=str(error),
            retryable=False,
            status_code=409,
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
            stack=_safe_stack(error),
        )
        return _error_response(
            request,
            kind="internal",
            message="Не вдалося виконати запит. Спробуй пізніше.",
            retryable=True,
            status_code=500,
        )

    @application.get("/", response_class=HTMLResponse)
    def homepage() -> str:
        return page()

    def health_payload() -> HealthResponse:
        storage_ready = selected_storage.is_ready()
        ready = bool(application.state.ready)
        provider_state = provider_breaker.snapshot()
        advice_state = advice_breaker.snapshot()
        degraded = (
            not ready
            or not storage_ready
            or provider_state["state"] != "closed"
            or advice_state["state"] != "closed"
            or not app_settings.ai_enabled
        )
        return HealthResponse(
            status="degraded" if degraded else "ok",
            version=app_settings.app_version,
            provider=app_settings.llm_provider,
            model=app_settings.llm_model,
            mode=app_settings.mode,
            storage="ok" if storage_ready else "unavailable",
            extra={
                "index": "loaded" if selected_advice_search.is_loaded else "not_loaded",
                "ai_enabled": str(app_settings.ai_enabled).lower(),
                "ready": str(ready).lower(),
                "commit": (
                    app_settings.deployment_commit
                    if app_settings.deployment_commit != "dev"
                    else app_settings.app_version
                ),
                "prompt_version": app_settings.prompt_version,
                "model": app_settings.llm_model,
                "demo_access_required": str(
                    app_settings.app_env == "production"
                    and bool(app_settings.demo_token)
                ).lower(),
                "provider_breaker": str(provider_state["state"]),
                "provider_breaker_since": str(provider_state["since"] or ""),
                "advice_breaker": str(advice_state["state"]),
                "advice_breaker_since": str(advice_state["since"] or ""),
            },
            uptime_s=max(0, int(time.monotonic() - application.state.started_at)),
        )

    @application.get("/api/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        return health_payload()

    @application.get("/api/version")
    def version() -> dict[str, str]:
        return {
            "commit": (
                app_settings.deployment_commit
                if app_settings.deployment_commit != "dev"
                else app_settings.app_version
            ),
            "model": app_settings.llm_model,
            "prompt_version": app_settings.prompt_version,
            "app_version": app_settings.app_version,
        }

    @application.get("/api/ui-config", response_model=UIConfigResponse)
    def ui_config() -> UIConfigResponse:
        return UIConfigResponse(
            analysis_text=_input_limits(AnalysisInput, "text"),
            advice_query=_input_limits(AdviceSearchInput, "query"),
        )

    @application.get(
        "/api/ready",
        response_model=HealthResponse,
        responses={503: {"model": ErrorEnvelope}},
    )
    def readiness(request: Request) -> HealthResponse:
        result = health_payload()
        if result.storage != "ok" or result.extra.get("ready") != "true":
            if result.storage != "ok":
                raise StorageError("Сховище недоступне")
            raise StorageError("Сервіс ще не готовий приймати запити")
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

    def run_analysis_job(job_id: str, text: str) -> None:
        if not jobs.start(job_id):
            return
        request_id = jobs.get(job_id).request_id
        telemetry.event(request_id, "jobs", "job_started")
        try:
            result = service.analyze(
                text,
                request_id=request_id,
                is_cancelled=lambda: jobs.cancellation_requested(job_id),
            )
        except AnalysisCancelledError:
            jobs.finish_cancelled(
                job_id,
                ErrorDetails(
                    kind="cancelled",
                    message="Запит скасовано. Модель могла завершити поточний виклик.",
                    retryable=False,
                    request_id=request_id,
                ),
            )
            telemetry.event(request_id, "jobs", "job_cancelled")
        except ProviderError as error:
            if jobs.cancellation_requested(job_id):
                jobs.finish_cancelled(
                    job_id,
                    ErrorDetails(
                        kind="cancelled",
                        message="Запит скасовано.",
                        retryable=False,
                        request_id=request_id,
                    ),
                )
                telemetry.event(request_id, "jobs", "job_cancelled")
                return
            jobs.fail(
                job_id,
                ErrorDetails(
                    kind=error.kind,
                    message=error.message,
                    retryable=error.retryable,
                    request_id=request_id,
                    retry_after_s=error.retry_after_s,
                ),
            )
            telemetry.event(
                request_id,
                "jobs",
                "job_failed",
                kind=error.kind,
            )
        except Exception as error:
            telemetry.event(
                request_id,
                "jobs",
                "job_failed",
                exception_type=type(error).__name__,
                stack=_safe_stack(error),
            )
            failure = ErrorDetails(
                kind="internal",
                message="Не вдалося виконати аналіз. Спробуй пізніше.",
                retryable=True,
                request_id=request_id,
            )
            if jobs.cancellation_requested(job_id):
                jobs.finish_cancelled(job_id, failure)
            else:
                jobs.fail(job_id, failure)
        else:
            if jobs.cancellation_requested(job_id):
                jobs.finish_cancelled(
                    job_id,
                    ErrorDetails(
                        kind="cancelled",
                        message="Запит скасовано. Результат не збережено.",
                        retryable=False,
                        request_id=request_id,
                    ),
                )
                telemetry.event(request_id, "jobs", "job_cancelled")
                return
            jobs.complete(job_id, result)
            telemetry.event(request_id, "jobs", "job_completed")

    @application.post(
        "/api/jobs",
        response_model=AnalysisJobResponse,
        status_code=202,
        responses={
            200: {"model": AnalysisJobResponse},
            409: {"model": ErrorEnvelope},
            422: {"model": ErrorEnvelope},
            503: {"model": ErrorEnvelope},
        },
    )
    def create_analysis_job(
        request: Request,
        response: Response,
        payload: AnalysisInput,
        idempotency_key: str = Header(
            ...,
            min_length=16,
            max_length=128,
            alias="Idempotency-Key",
        ),
    ) -> AnalysisJobResponse | JSONResponse:
        job, created = jobs.create(
            idempotency_key=idempotency_key,
            input_digest=jobs.digest_input(payload.text),
            request_id=request.state.request_id,
        )
        if not created:
            response.status_code = 200
            return job
        try:
            executor.submit(run_analysis_job, job.id, payload.text)
        except RuntimeError as error:
            telemetry.event(
                request.state.request_id,
                "jobs",
                "job_submit_failed",
                exception_type=type(error).__name__,
            )
            jobs.fail(
                job.id,
                ErrorDetails(
                    kind="service_unavailable",
                    message="Сервіс тимчасово не може прийняти завдання.",
                    retryable=True,
                    request_id=request.state.request_id,
                ),
            )
            return _error_response(
                request,
                kind="service_unavailable",
                message="Сервіс тимчасово не може прийняти завдання.",
                retryable=True,
                status_code=503,
            )
        telemetry.event(
            request.state.request_id,
            "jobs",
            "job_accepted",
        )
        return job

    @application.get("/api/jobs/{job_id}", response_model=AnalysisJobResponse)
    def get_analysis_job(job_id: str) -> AnalysisJobResponse:
        return jobs.get(job_id)

    @application.post(
        "/api/jobs/{job_id}/cancel",
        response_model=AnalysisJobResponse,
        status_code=202,
        responses={
            404: {"model": ErrorEnvelope},
            409: {"model": ErrorEnvelope},
        },
    )
    def cancel_analysis_job(job_id: str) -> AnalysisJobResponse:
        return jobs.cancel(job_id)

    @application.get("/api/jobs/{job_id}/events")
    async def analysis_job_events(
        request: Request,
        job_id: str,
        last_event_id: int = Header(0, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        jobs.get(job_id)

        async def event_stream():
            sequence = max(0, last_event_id)
            while not await request.is_disconnected():
                current = jobs.get(job_id)
                events = jobs.events_since(job_id, sequence)
                for event in events:
                    sequence = event.sequence
                    yield (
                        f"id: {event.sequence}\n"
                        f"event: update\n"
                        f"data: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n"
                    )
                if current.status in {"succeeded", "failed", "cancelled"}:
                    if sequence >= jobs.last_sequence(job_id):
                        break
                await asyncio.sleep(0.25)

        return StreamingResponse(
            event_stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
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
            provenance=AnalysisProvenance(
                method="local_rules",
                provider="local",
                model="signalcheck-baseline-v1",
                provider_kind="degraded",
            ),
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
        cache_control: str | None = Header(None, alias="Cache-Control"),
    ) -> AdviceSearchResponse:
        try:
            advice_breaker.before_call()
        except CircuitOpenError as error:
            telemetry.event(
                request.state.request_id,
                "advice_search",
                "breaker_rejected_call",
                dependency=error.dependency,
                breaker="open",
            )
            raise AdviceSearchError(
                "Пошук порад тимчасово недоступний.",
                kind="circuit_open",
                retry_after_s=error.retry_after_s,
            ) from error
        started = time.monotonic()
        try:
            results, cached = selected_advice_search.search_with_cache(
                payload.query,
                bypass_cache=cache_control == "no-cache",
            )
        except AdviceSearchError as error:
            opened = advice_breaker.record_failure(error.kind)
            telemetry.event(
                request.state.request_id,
                "advice_search",
                "search_failed",
                stage="embedding_search",
                kind=error.kind,
                breaker="open" if opened else str(advice_breaker.snapshot()["state"]),
                elapsed_ms=round((time.monotonic() - started) * 1000, 2),
            )
            raise
        advice_breaker.record_success()
        telemetry.event(
            request.state.request_id,
            "advice_search",
            "search_completed",
            stage="embedding_search",
            result_count=len(results),
            cached=cached,
            provider="fastembed",
            model=EMBEDDING_MODEL,
            elapsed_ms=round((time.monotonic() - started) * 1000, 2),
        )
        return AdviceSearchResponse(
            model=EMBEDDING_MODEL,
            cached=cached,
            results=[
                AdviceSearchResult.model_validate(result.model_dump(mode="json"))
                for result in results
            ],
        )

    return application


app = create_app()
