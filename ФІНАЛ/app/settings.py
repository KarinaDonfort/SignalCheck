import os
import math
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "mock"
    llm_model: str = "signalcheck-mock-v1"
    llm_api_key: str = field(default="", repr=False)
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_timeout_s: float = 5.0
    llm_total_timeout_s: float = 14.0
    llm_connect_timeout_s: float = 2.0
    llm_read_idle_timeout_s: float = 5.0
    llm_max_attempts: int = 2
    llm_max_calls_per_request: int = 3
    retry_base_delay_s: float = 0.2
    retry_max_delay_s: float = 1.0
    max_concurrent_provider_calls: int = 4
    provider_queue_timeout_s: float = 0.5
    breaker_failure_threshold: int = 3
    breaker_recovery_timeout_s: float = 20.0
    client_rate_limit: int = 30
    client_rate_window_s: float = 60.0
    ai_enabled: bool = True
    advice_cache_ttl_s: float = 300.0
    llm_input_price_per_million: float = 0.75
    llm_output_price_per_million: float = 3.75
    db_path: str = "state/signalcheck.sqlite3"
    log_file: str | None = "logs/signalcheck.log"
    app_version: str = "dev"
    mock_delay_ms: int = 0
    mock_failure_rate: float = 0.0
    mock_failure_kind: str = "unavailable"
    prompt_version: str = "v1"
    prompt_temperature: float = 0.0
    prompt_max_tokens: int = 800
    budget_daily_usd: float = 1.0
    budget_max_calls: int = 100
    record_mode: str = "replay"
    recordings_dir: str = "tests/recordings"
    app_env: str = "development"
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: tuple[str, ...] = ()
    docs_enabled: bool = True
    demo_token: str = field(default="", repr=False)
    deployment_commit: str = "dev"
    log_level: str = "INFO"
    data_dir: str = "state"

    @classmethod
    def from_env(cls, values: Mapping[str, str] | None = None) -> "Settings":
        if values is None:
            project_root = Path(__file__).resolve().parents[1]
            load_dotenv(project_root / ".env", override=False)
            source = os.environ
        else:
            source = values

        provider = source.get("LLM_PROVIDER", "mock").strip().lower()
        if provider not in {"mock", "gemini", "openai", "recorded"}:
            raise SettingsError("LLM_PROVIDER має бути mock, gemini, openai або recorded")

        api_key = source.get("LLM_API_KEY", "").strip()
        if provider not in {"mock", "recorded"} and not api_key:
            raise SettingsError("LLM_API_KEY потрібен для вибраного провайдера")
        model = source.get("LLM_MODEL", "signalcheck-mock-v1").strip()
        if not model:
            raise SettingsError("LLM_MODEL не може бути порожнім")
        db_path = source.get("DB_PATH", "state/signalcheck.sqlite3").strip()
        if not db_path:
            raise SettingsError("DB_PATH не може бути порожнім")

        try:
            timeout_s = float(source.get("LLM_TIMEOUT_S", "5"))
            total_timeout_s = float(
                source.get("LLM_TOTAL_TIMEOUT_S", str(timeout_s))
            )
            connect_timeout_s = float(source.get("LLM_CONNECT_TIMEOUT_S", "2"))
            read_idle_timeout_s = float(source.get("LLM_READ_IDLE_TIMEOUT_S", "5"))
            max_attempts = int(source.get("LLM_MAX_ATTEMPTS", "2"))
            max_calls = int(source.get("LLM_MAX_CALLS_PER_REQUEST", "3"))
            retry_base_delay_s = float(source.get("RETRY_BASE_DELAY_S", "0.2"))
            retry_max_delay_s = float(source.get("RETRY_MAX_DELAY_S", "1"))
            max_concurrent_calls = int(source.get("MAX_CONCURRENT_PROVIDER_CALLS", "4"))
            provider_queue_timeout_s = float(source.get("PROVIDER_QUEUE_TIMEOUT_S", "0.5"))
            breaker_threshold = int(source.get("BREAKER_FAILURE_THRESHOLD", "3"))
            breaker_recovery_s = float(source.get("BREAKER_RECOVERY_TIMEOUT_S", "20"))
            client_rate_limit = int(source.get("CLIENT_RATE_LIMIT", "30"))
            client_rate_window_s = float(source.get("CLIENT_RATE_WINDOW_S", "60"))
            advice_cache_ttl_s = float(source.get("ADVICE_CACHE_TTL_S", "300"))
            delay_ms = int(source.get("MOCK_DELAY_MS", "0"))
            failure_rate = float(source.get("MOCK_FAILURE_RATE", "0"))
            temperature = float(source.get("PROMPT_TEMPERATURE", "0"))
            max_tokens = int(source.get("PROMPT_MAX_TOKENS", "800"))
            budget_daily_usd = float(source.get("BUDGET_DAILY_USD", "1"))
            budget_max_calls = int(source.get("BUDGET_MAX_CALLS", "100"))
            input_price = float(source.get("LLM_INPUT_PRICE_PER_MILLION", "0.75"))
            output_price = float(source.get("LLM_OUTPUT_PRICE_PER_MILLION", "3.75"))
        except ValueError as error:
            raise SettingsError("Перевірте числові значення конфігурації") from error

        if not all(
            math.isfinite(value)
            for value in (
                timeout_s,
                total_timeout_s,
                connect_timeout_s,
                read_idle_timeout_s,
                retry_base_delay_s,
                retry_max_delay_s,
                provider_queue_timeout_s,
                breaker_recovery_s,
                client_rate_window_s,
                advice_cache_ttl_s,
                failure_rate,
                temperature,
                budget_daily_usd,
                input_price,
                output_price,
            )
        ):
            raise SettingsError("Числові параметри конфігурації мають бути скінченними")
        if min(timeout_s, total_timeout_s, connect_timeout_s, read_idle_timeout_s) <= 0:
            raise SettingsError("Таймаути мають бути більшими за 0")
        if total_timeout_s <= 0:
            raise SettingsError("LLM_TOTAL_TIMEOUT_S має бути більшим за 0")
        if max_attempts < 1 or max_calls < 1 or max_calls < max_attempts:
            raise SettingsError("Перевірте межі повторів і звертань на запит")
        if retry_base_delay_s < 0 or retry_max_delay_s < retry_base_delay_s:
            raise SettingsError("Перевірте межі паузи між повторами")
        if max_concurrent_calls < 1 or provider_queue_timeout_s <= 0:
            raise SettingsError("Перевірте ліміт одночасних викликів")
        if breaker_threshold < 1 or breaker_recovery_s <= 0:
            raise SettingsError("Перевірте параметри запобіжника")
        if client_rate_limit < 1 or client_rate_window_s <= 0:
            raise SettingsError("Перевірте ліміт запитів клієнта")
        if advice_cache_ttl_s < 0:
            raise SettingsError("ADVICE_CACHE_TTL_S не може бути від'ємним")
        if delay_ms < 0:
            raise SettingsError("MOCK_DELAY_MS не може бути від'ємним")
        if not 0 <= failure_rate <= 1:
            raise SettingsError("MOCK_FAILURE_RATE має бути в межах від 0 до 1")
        if not 0 <= temperature <= 2:
            raise SettingsError("PROMPT_TEMPERATURE має бути в межах від 0 до 2")
        if max_tokens <= 0:
            raise SettingsError("PROMPT_MAX_TOKENS має бути більшим за 0")
        if budget_daily_usd < 0 or budget_max_calls < 0:
            raise SettingsError("Ліміти бюджету не можуть бути від'ємними")
        if input_price < 0 or output_price < 0:
            raise SettingsError("Ціни токенів не можуть бути від'ємними")

        failure_kind = source.get("MOCK_FAILURE_KIND", "unavailable").strip().lower()
        allowed_failures = {
            "timeout",
            "rate_limit",
            "auth",
            "unavailable",
            "invalid_json",
            "mid_stream",
        }
        if failure_kind not in allowed_failures:
            raise SettingsError(
                "MOCK_FAILURE_KIND має бути timeout, rate_limit, unavailable, "
                "auth, invalid_json або mid_stream"
            )

        record_mode = source.get("RECORD_MODE", "replay").strip().lower()
        if record_mode not in {"replay", "record", "passthrough"}:
            raise SettingsError("RECORD_MODE має бути replay, record або passthrough")

        configured_version = source.get("APP_VERSION", "").strip()
        ai_enabled_value = source.get("AI_ENABLED", "1").strip().lower()
        if ai_enabled_value not in {"1", "0", "true", "false", "yes", "no"}:
            raise SettingsError("AI_ENABLED має бути 1/0 або true/false")
        app_env = source.get("APP_ENV", "development").strip().lower()
        if app_env not in {"development", "test", "production"}:
            raise SettingsError("APP_ENV має бути development, test або production")
        host = source.get("HOST", "127.0.0.1").strip()
        if not host:
            raise SettingsError("HOST не може бути порожнім")
        try:
            port = int(source.get("PORT", "8000"))
        except ValueError as error:
            raise SettingsError("PORT має бути цілим числом") from error
        if not 1 <= port <= 65535:
            raise SettingsError("PORT має бути в межах 1–65535")
        cors_origins = tuple(
            origin.strip()
            for origin in source.get("CORS_ORIGINS", "").split(",")
            if origin.strip()
        )
        docs_enabled_value = source.get(
            "DOCS_ENABLED",
            "0" if app_env == "production" else "1",
        ).strip().lower()
        if docs_enabled_value not in {"1", "0", "true", "false", "yes", "no"}:
            raise SettingsError("DOCS_ENABLED має бути 1/0 або true/false")
        demo_token = source.get("DEMO_TOKEN", "").strip()
        deployment_commit = (
            source.get("RENDER_GIT_COMMIT", "").strip()
            or source.get("DEPLOYMENT_COMMIT", "").strip()
            or configured_version
            or _git_version()
        )
        log_level = source.get("LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise SettingsError("LOG_LEVEL має бути DEBUG, INFO, WARNING, ERROR або CRITICAL")
        data_dir = source.get("DATA_DIR", "state").strip()
        if not data_dir:
            raise SettingsError("DATA_DIR не може бути порожнім")
        configured_db_path = db_path
        if app_env == "production" and db_path == "state/signalcheck.sqlite3":
            if data_dir.startswith("/"):
                configured_db_path = f"{data_dir.rstrip('/')}/signalcheck.sqlite3"
            else:
                configured_db_path = str(Path(data_dir) / "signalcheck.sqlite3")

        if app_env == "production":
            if provider not in {"mock", "recorded"} and not api_key:
                raise SettingsError("У production-поточному провайдері потрібен LLM_API_KEY")
            if not demo_token:
                raise SettingsError("У production потрібен DEMO_TOKEN")
            if not cors_origins:
                raise SettingsError("У production потрібні CORS_ORIGINS")
        return cls(
            llm_provider=provider,
            llm_model=model,
            llm_api_key=api_key,
            llm_base_url=source.get(
                "LLM_BASE_URL",
                "https://generativelanguage.googleapis.com/v1beta/openai/",
            ).strip(),
            llm_timeout_s=timeout_s,
            llm_total_timeout_s=total_timeout_s,
            llm_connect_timeout_s=connect_timeout_s,
            llm_read_idle_timeout_s=read_idle_timeout_s,
            llm_max_attempts=max_attempts,
            llm_max_calls_per_request=max_calls,
            retry_base_delay_s=retry_base_delay_s,
            retry_max_delay_s=retry_max_delay_s,
            max_concurrent_provider_calls=max_concurrent_calls,
            provider_queue_timeout_s=provider_queue_timeout_s,
            breaker_failure_threshold=breaker_threshold,
            breaker_recovery_timeout_s=breaker_recovery_s,
            client_rate_limit=client_rate_limit,
            client_rate_window_s=client_rate_window_s,
            ai_enabled=ai_enabled_value in {"1", "true", "yes"},
            advice_cache_ttl_s=advice_cache_ttl_s,
            llm_input_price_per_million=input_price,
            llm_output_price_per_million=output_price,
            db_path=configured_db_path,
            log_file=source.get("LOG_FILE", "logs/signalcheck.log").strip() or None,
            app_version=configured_version or _git_version(),
            mock_delay_ms=delay_ms,
            mock_failure_rate=failure_rate,
            mock_failure_kind=failure_kind,
            prompt_version=source.get("PROMPT_VERSION", "v1").strip() or "v1",
            prompt_temperature=temperature,
            prompt_max_tokens=max_tokens,
            budget_daily_usd=budget_daily_usd,
            budget_max_calls=budget_max_calls,
            record_mode=record_mode,
            recordings_dir=source.get(
                "RECORDINGS_DIR",
                "tests/recordings",
            ).strip(),
            app_env=app_env,
            host=host,
            port=port,
            cors_origins=cors_origins,
            docs_enabled=docs_enabled_value in {"1", "true", "yes"},
            demo_token=demo_token,
            deployment_commit=deployment_commit,
            log_level=log_level,
            data_dir=data_dir,
        )

    @property
    def mode(self) -> str:
        return "mock" if self.llm_provider == "mock" else "real"


def _git_version() -> str:
    project_root = Path(__file__).resolve().parents[1]
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=1,
        )
    except (OSError, subprocess.SubprocessError):
        return "dev"
    return result.stdout.strip() or "dev"
