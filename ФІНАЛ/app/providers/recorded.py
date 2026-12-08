import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from app.models import ProviderRequest, ProviderResponse
from app.prompting import render_analysis_messages
from app.providers.base import ProviderError
from app.providers.openai_compat import OpenAICompatibleProvider
from app.settings import Settings
from app.telemetry import Telemetry


class RecordedProvider:
    def __init__(self, settings: Settings, telemetry: Telemetry) -> None:
        self.settings = settings
        self.telemetry = telemetry
        self.calls = 0
        project_root = Path(__file__).resolve().parents[2]
        self.directory = project_root / settings.recordings_dir
        self.directory.mkdir(parents=True, exist_ok=True)

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.calls += 1
        messages = render_analysis_messages(request.text, self.settings.prompt_version)
        key = hashlib.sha256(
            json.dumps(
                {
                    "model": request.model,
                    "messages": messages,
                    "temperature": self.settings.prompt_temperature,
                    "max_tokens": self.settings.prompt_max_tokens,
                },
                ensure_ascii=False,
                sort_keys=True,
            ).encode("utf-8")
        ).hexdigest()
        path = self.directory / f"{key}.json"

        if self.settings.record_mode in {"replay", "record"} and path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return ProviderResponse(
                    output=data["output"],
                    provider="recorded",
                    model=data.get("model", request.model),
                    input_tokens=int(data.get("usage", {}).get("input_tokens", 0)),
                    output_tokens=int(data.get("usage", {}).get("output_tokens", 0)),
                    cost_usd=float(data.get("cost_usd", 0)),
                )
            except (KeyError, json.JSONDecodeError, TypeError, ValueError) as error:
                raise ProviderError(
                    "invalid_output",
                    "Запис провайдера пошкоджений",
                    retryable=False,
                    status_code=502,
                ) from error

        if self.settings.record_mode == "replay":
            raise ProviderError(
                "provider_unavailable",
                "Запис для цього запиту відсутній",
                retryable=False,
                status_code=503,
            )

        live = OpenAICompatibleProvider(self.settings, self.telemetry)
        response = live.generate(request)
        if self.settings.record_mode in {"record", "passthrough"}:
            record = {
                "model": response.model,
                "output": response.output,
                "usage": {
                    "input_tokens": response.input_tokens,
                    "output_tokens": response.output_tokens,
                },
                "cost_usd": response.cost_usd,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
            }
            path.write_text(
                json.dumps(record, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return response
