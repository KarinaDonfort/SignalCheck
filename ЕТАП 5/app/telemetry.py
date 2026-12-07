import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path


def configure_logging(log_file: str | None) -> logging.Logger:
    logger = logging.getLogger("signalcheck")
    logger.setLevel(logging.INFO)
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
            logger.addHandler(logging.FileHandler(log_path, encoding="utf-8"))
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
            **fields,
        }
        self.logger.info(
            json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        )
