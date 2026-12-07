import argparse
import json
import logging

from app.models import ProviderRequest
from app.providers.base import ProviderError
from app.providers.mock import MockProvider
from app.settings import Settings
from app.telemetry import Telemetry


def run_faults() -> dict[str, object]:
    rows: list[dict[str, object]] = []
    kinds = ("timeout", "rate_limit", "auth", "unavailable", "invalid_json", "mid_stream")

    for kind in kinds:
        settings = Settings(
            llm_provider="mock",
            llm_model="fault-injection-mock",
            mock_failure_rate=1,
            mock_failure_kind=kind,
            db_path=":memory:",
            log_file=None,
        )
        provider = MockProvider(settings, Telemetry(logging.getLogger("fault-injection")))
        try:
            response = provider.generate(
                ProviderRequest(
                    request_id=f"fault-{kind}",
                    text="Синтетичний тест.",
                    model=settings.llm_model,
                    timeout_s=1,
                )
            )
        except ProviderError as error:
            rows.append(
                {
                    "kind": kind,
                    "error_kind": error.kind,
                    "retryable": error.retryable,
                    "status_code": error.status_code,
                    "retry_after_s": error.retry_after_s,
                    "passed": True,
                }
            )
        else:
            if kind == "invalid_json":
                try:
                    import json
                    json.loads(response.output)
                except (json.JSONDecodeError, TypeError):
                    rows.append(
                        {
                            "kind": kind,
                            "error_kind": "invalid_output",
                            "retryable": False,
                            "status_code": 502,
                            "retry_after_s": None,
                            "passed": True,
                        }
                    )
                else:
                    rows.append({"kind": kind, "passed": False})
            else:
                rows.append({"kind": kind, "passed": False})

    return {
        "cases": len(rows),
        "passed": sum(bool(row["passed"]) for row in rows),
        "failed": sum(not bool(row["passed"]) for row in rows),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate an offline fault-injection report for SignalCheck mock failures."
    )
    parser.add_argument("--out")
    args = parser.parse_args()

    report = run_faults()
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.out:
        from pathlib import Path

        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
