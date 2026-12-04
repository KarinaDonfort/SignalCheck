import os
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
    llm_timeout_s: float = 5.0
    db_path: str = "state/signalcheck.sqlite3"
    log_file: str | None = "logs/signalcheck.log"
    app_version: str = "dev"
    mock_delay_ms: int = 0
    mock_failure_rate: float = 0.0
    mock_failure_kind: str = "unavailable"

    @classmethod
    def from_env(cls, values: Mapping[str, str] | None = None) -> "Settings":
        if values is None:
            project_root = Path(__file__).resolve().parents[1]
            load_dotenv(project_root / ".env", override=False)
            source = os.environ
        else:
            source = values

        provider = source.get("LLM_PROVIDER", "mock").strip().lower()
        if provider not in {"mock", "gemini"}:
            raise SettingsError("LLM_PROVIDER має бути mock або gemini")

        api_key = source.get("LLM_API_KEY", "").strip()
        if provider != "mock" and not api_key:
            raise SettingsError("LLM_API_KEY потрібен для вибраного провайдера")
        model = source.get("LLM_MODEL", "signalcheck-mock-v1").strip()
        if not model:
            raise SettingsError("LLM_MODEL не може бути порожнім")
        db_path = source.get("DB_PATH", "state/signalcheck.sqlite3").strip()
        if not db_path:
            raise SettingsError("DB_PATH не може бути порожнім")

        try:
            timeout_s = float(source.get("LLM_TIMEOUT_S", "5"))
            delay_ms = int(source.get("MOCK_DELAY_MS", "0"))
            failure_rate = float(source.get("MOCK_FAILURE_RATE", "0"))
        except ValueError as error:
            raise SettingsError("Перевірте числові значення конфігурації") from error

        if timeout_s <= 0:
            raise SettingsError("LLM_TIMEOUT_S має бути більшим за 0")
        if delay_ms < 0:
            raise SettingsError("MOCK_DELAY_MS не може бути від'ємним")
        if not 0 <= failure_rate <= 1:
            raise SettingsError("MOCK_FAILURE_RATE має бути в межах від 0 до 1")

        failure_kind = source.get("MOCK_FAILURE_KIND", "unavailable").strip().lower()
        allowed_failures = {
            "timeout",
            "rate_limit",
            "unavailable",
            "invalid_json",
            "mid_stream",
        }
        if failure_kind not in allowed_failures:
            raise SettingsError(
                "MOCK_FAILURE_KIND має бути timeout, rate_limit, unavailable, "
                "invalid_json або mid_stream"
            )

        configured_version = source.get("APP_VERSION", "").strip()
        return cls(
            llm_provider=provider,
            llm_model=model,
            llm_api_key=api_key,
            llm_timeout_s=timeout_s,
            db_path=db_path,
            log_file=source.get("LOG_FILE", "logs/signalcheck.log").strip() or None,
            app_version=configured_version or _git_version(),
            mock_delay_ms=delay_ms,
            mock_failure_rate=failure_rate,
            mock_failure_kind=failure_kind,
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
