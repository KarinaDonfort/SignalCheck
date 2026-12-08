import json
import logging
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path


_ALLOWED_FIELDS = {
    "method",
    "path",
    "status_code",
    "provider",
    "model",
    "prompt_version",
    "schema_version",
    "attempt",
    "elapsed_ms",
    "duration_ms",
    "queue_ms",
    "ttft_ms",
    "kind",
    "retryable",
    "retry_after_s",
    "cached",
    "fallback",
    "provider_kind",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "reserved_cost_usd",
    "indicator_count",
    "risk_level",
    "result_count",
    "error_type",
    "exception_type",
    "dependency",
    "breaker",
    "breaker_since",
    "stage",
    "cache_key_version",
    "total_calls",
    "stack",
}


def configure_logging(log_file: str | None, level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger("signalcheck")
    logger.setLevel(getattr(logging, level, logging.INFO))
    logger.propagate = True

    if not any(getattr(handler, "_signalcheck_console", False) for handler in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler._signalcheck_console = True
        logger.addHandler(handler)

    if log_file:
        log_path = Path(log_file).resolve()
        if not any(
            getattr(handler, "baseFilename", None) == str(log_path)
            for handler in logger.handlers
        ):
            log_path.parent.mkdir(parents=True, exist_ok=True)
            logger.addHandler(
                RotatingFileHandler(
                    log_path,
                    maxBytes=5 * 1024 * 1024,
                    backupCount=3,
                    encoding="utf-8",
                )
            )
    return logger


class Telemetry:
    def __init__(self, logger: logging.Logger) -> None:
        self.logger = logger

    def event(
        self,
        request_id: str,
        layer: str,
        event: str,
        **fields: str | int | float | bool,
    ) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id,
            "layer": layer,
            "event": event,
            **{
                key: value
                for key, value in fields.items()
                if key in _ALLOWED_FIELDS
                and isinstance(value, (str, int, float, bool))
            },
        }
        self.logger.info(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        )
