import argparse
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


FAILURE_EVENTS = {
    "client_limit_rejected",
    "job_failed",
    "provider_attempt_failed",
    "search_failed",
    "unhandled_error",
}


def summarize_events(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    layers: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    daily_cost: Counter[str] = Counter()
    retries = 0
    cache_hits = 0
    cache_misses = 0
    event_count = 0

    for record in records:
        event_count += 1
        layer = record.get("layer")
        if isinstance(layer, str):
            layers[layer] += 1

        event = record.get("event")
        if event == "retry_scheduled":
            retries += 1
        if event in FAILURE_EVENTS:
            kind = record.get("kind")
            if isinstance(kind, str):
                failures[kind] += 1

        if event == "search_completed" and isinstance(record.get("cached"), bool):
            if record["cached"]:
                cache_hits += 1
            else:
                cache_misses += 1

        cost = record.get("cost_usd")
        timestamp = record.get("timestamp")
        if event == "provider_attempt_completed" and isinstance(cost, (int, float)):
            if math.isfinite(cost) and isinstance(timestamp, str):
                try:
                    parsed_timestamp = datetime.fromisoformat(
                        timestamp.replace("Z", "+00:00")
                    )
                except ValueError:
                    continue
                if parsed_timestamp.tzinfo is None:
                    parsed_timestamp = parsed_timestamp.replace(tzinfo=timezone.utc)
                day = parsed_timestamp.astimezone(timezone.utc).date()
                daily_cost[day.isoformat()] += cost

    return {
        "events": event_count,
        "events_by_layer": dict(sorted(layers.items())),
        "failures_by_kind": dict(sorted(failures.items())),
        "retries_scheduled": retries,
        "advice_cache": {"hits": cache_hits, "misses": cache_misses},
        "provider_cost_usd_by_utc_day": {
            day: round(cost, 8) for day, cost in sorted(daily_cost.items())
        },
    }


def read_jsonl(paths: list[Path]) -> tuple[list[dict[str, Any]], int]:
    records: list[dict[str, Any]] = []
    malformed = 0
    for path in paths:
        with path.open(encoding="utf-8") as source:
            for line in source:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    malformed += 1
                    continue
                if isinstance(record, dict):
                    records.append(record)
                else:
                    malformed += 1
    return records, malformed


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Агрегує метрики з JSONL-телеметрії SignalCheck без виведення вмісту подій."
    )
    parser.add_argument("logs", nargs="+", type=Path, help="Один або кілька JSONL-файлів")
    args = parser.parse_args()

    try:
        records, malformed = read_jsonl(args.logs)
    except OSError as error:
        parser.error(f"не вдалося прочитати файл телеметрії: {error}")
    report = summarize_events(records)
    report["malformed_lines"] = malformed
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
