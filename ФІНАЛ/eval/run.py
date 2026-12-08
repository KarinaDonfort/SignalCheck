import argparse
import json
import math
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.main import AnalyzeRequest, analyze, create_app
from app.providers.base import ProviderError
from app.settings import Settings
from app.storage import MemoryStorage


CASES_PATH = Path(__file__).parent / "cases.json"


def evaluate_case(
    case: dict,
    target: str = "mock",
    metrics: dict | None = None,
) -> list:
    failures = []
    started = time.perf_counter()
    gateway = None
    try:
        request = AnalyzeRequest.model_validate(case["input"])
        status = 422
        result = None
        if target == "mock":
            settings = Settings(
                llm_provider="mock",
                llm_model="signalcheck-mock-v1",
                llm_api_key="",
                db_path=":memory:",
                log_file=None,
            )
            app = create_app(settings=settings, storage=MemoryStorage())
        else:
            settings = Settings.from_env()
            app = create_app(settings=settings, storage=MemoryStorage())
        gateway = app.state.service.orchestrator.gateway
        if target in {"mock", "openai-compatible"}:
            response = app.state.service.analyze(
                request.text,
                request_id=f"eval-{uuid.uuid4().hex}",
            )
            status = 200
            result = response.model_dump()
    except ValidationError:
        status = 422
        result = None
    except ProviderError as error:
        status = error.status_code
        result = None
        failures.append({"check": "provider", "expected": "success", "actual": error.kind})

    if status == 422:
        result = None

    for expectation in case["expect"]:
        check = expectation["check"]
        value = expectation["value"]
        if check == "http_status":
            passed = status == value
        elif status != 200 or result is None:
            passed = False
        elif check == "risk_level":
            passed = result["risk_level"] == value
        elif check == "indicator_count":
            passed = len(result["indicators"]) == value
        elif check == "indicator_categories_include":
            actual = {item["category"] for item in result["indicators"]}
            passed = set(value).issubset(actual)
        elif check == "evidence_exact":
            text = case["input"]["text"]
            passed = all(item["evidence"] in text for item in result["indicators"]) == value
        else:
            raise ValueError(f"Unknown evaluation check: {check}")
        if not passed:
            failures.append({"check": check, "expected": value})
    if metrics is not None:
        responses = gateway.responses if gateway is not None else []
        metrics.update(
            {
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
                "provider_attempts": gateway.provider_attempts if gateway is not None else 0,
                "provider_responses": len(responses),
                "input_tokens": sum(response.input_tokens for response in responses),
                "output_tokens": sum(response.output_tokens for response in responses),
                "estimated_cost_usd": round(
                    sum(response.cost_usd for response in responses),
                    8,
                ),
            }
        )
        metrics["http_status"] = status
        if result is not None:
            indicators = result["indicators"]
            metrics["risk_level"] = result["risk_level"]
            metrics["indicator_categories"] = sorted(
                {item["category"] for item in indicators}
            )
            metrics["evidence_count"] = len(indicators)
            metrics["evidence_valid_count"] = sum(
                item["evidence"] in case["input"]["text"] for item in indicators
            )
            metrics["provider_kind"] = result["provenance"]["provider_kind"]
            metrics["provider_name"] = result["provenance"]["provider"]
            metrics["model"] = result["provenance"]["model"]
        else:
            metrics.update(
                {
                    "risk_level": None,
                    "indicator_categories": [],
                    "evidence_count": 0,
                    "evidence_valid_count": 0,
                    "provider_kind": None,
                    "provider_name": None,
                    "model": None,
                }
            )
    return failures


def summarize_results(cases: list[dict], runs: list[dict]) -> dict:
    cases_by_id = {case["id"]: case for case in cases}
    passed = sum(not run["failures"] for run in runs)
    attempts_by_id: dict[str, list[bool]] = {}
    for run in runs:
        attempts_by_id.setdefault(run["id"], []).append(not run["failures"])
    latencies = sorted(
        run["metrics"]["elapsed_ms"]
        for run in runs
        if run["metrics"].get("provider_attempts", 0) > 0
        and "elapsed_ms" in run["metrics"]
    )
    p95_latency_ms = (
        latencies[math.ceil(0.95 * len(latencies)) - 1] if latencies else None
    )

    positive_cases = 0
    detected_positive_cases = 0
    benign_cases = 0
    false_positive_cases = 0
    evidence_count = 0
    valid_evidence_count = 0
    for run in runs:
        case = cases_by_id[run["id"]]
        expected_level = next(
            (
                expectation["value"]
                for expectation in case["expect"]
                if expectation["check"] == "risk_level"
            ),
            None,
        )
        predicted_level = run["metrics"].get("risk_level")
        predicted_positive = predicted_level in {"medium", "high"}
        if expected_level in {"medium", "high"}:
            positive_cases += 1
            detected_positive_cases += predicted_positive
        elif expected_level == "low" and predicted_level is not None:
            benign_cases += 1
            false_positive_cases += predicted_positive
        evidence_count += run["metrics"].get("evidence_count", 0)
        valid_evidence_count += run["metrics"].get("evidence_valid_count", 0)

    def rate(numerator: int, denominator: int) -> float | None:
        return round(numerator / denominator, 4) if denominator else None
    pass_k_count = sum(
        bool(attempts) and all(attempts)
        for attempts in attempts_by_id.values()
    )
    pass_k = rate(pass_k_count, len(attempts_by_id)) if attempts_by_id else None

    total_cost = sum(
        run["metrics"].get("estimated_cost_usd", 0.0) for run in runs
    )
    provider_attempts = sum(
        run["metrics"].get("provider_attempts", 0) for run in runs
    )
    provider_responses = sum(
        run["metrics"].get("provider_responses", 0) for run in runs
    )
    provider_errors = sum(
        any(failure["check"] == "provider" for failure in run["failures"])
        for run in runs
    )
    p95_target_evaluated = len(latencies) >= 20
    p95_target_met = None
    if p95_target_evaluated and p95_latency_ms is not None:
        p95_target_met = p95_latency_ms <= 5000
    elif p95_latency_ms is not None and p95_latency_ms > 5000:
        p95_target_met = False
    return {
        "cases_total": len(runs),
        "cases_passed": passed,
        "case_pass_rate": rate(passed, len(runs)),
        "pass_k": pass_k,
        "pass_k_cases": pass_k_count,
        "risk_recall": rate(detected_positive_cases, positive_cases),
        "risk_cases": positive_cases,
        "benign_false_positive_rate": rate(false_positive_cases, benign_cases),
        "benign_cases": benign_cases,
        "evidence_exact_rate": rate(valid_evidence_count, evidence_count),
        "evidence_count": evidence_count,
        "provider_attempts": provider_attempts,
        "provider_response_rate": rate(provider_responses, provider_attempts),
        "provider_errors": provider_errors,
        "p95_sample_count": len(latencies),
        "p95_latency_ms": p95_latency_ms,
        "p95_target_ms": 5000,
        "p95_target_evaluated": p95_target_evaluated,
        "p95_target_met": p95_target_met,
        "estimated_cost_usd": round(total_cost, 8),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default="mock")
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--label", default="v1-mock")
    parser.add_argument("--out")
    parser.add_argument(
        "--kinds",
        help="Тільки види прикладів через кому: normal,edge,negative,adversarial",
    )
    parser.add_argument(
        "--ids",
        help="Тільки приклади з указаними ID через кому",
    )
    args = parser.parse_args()

    if args.target not in {"mock", "openai-compatible"}:
        raise SystemExit(f"Невідомий target: {args.target}")
    if args.target == "openai-compatible" and os.getenv("LIVE_TESTS") != "1":
        raise SystemExit("Live-прогон заблоковано: встановіть LIVE_TESTS=1")

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    if args.kinds:
        allowed = {item.strip() for item in args.kinds.split(",") if item.strip()}
        cases = [case for case in cases if case["kind"] in allowed]
        if not cases:
            raise SystemExit("Після фільтрації набору не залишилося прикладів")
    if args.ids:
        allowed_ids = {item.strip() for item in args.ids.split(",") if item.strip()}
        cases = [case for case in cases if case["id"] in allowed_ids]
        if not cases:
            raise SystemExit("Після фільтрації за ID не залишилося прикладів")
    runs = []
    for _ in range(args.k):
        for case in cases:
            metrics: dict = {}
            failures = evaluate_case(case, args.target, metrics)
            runs.append({
                "id": case["id"],
                "kind": case["kind"],
                "failures": failures,
                "metrics": metrics,
            })

    by_kind: dict[str, dict[str, int]] = {}
    failed = 0
    for run in runs:
        bucket = by_kind.setdefault(run["kind"], {"passed": 0, "failed": 0})
        if run["failures"]:
            failed += 1
            bucket["failed"] += 1
        else:
            bucket["passed"] += 1
        print(
            ("PASS " if not run["failures"] else "FAIL ")
            + f"{run['id']} ({run['kind']})"
        )

    print(f"\n{len(runs) - failed}/{len(runs)} прикладів пройшли")
    report = {
        "label": args.label,
        "target": args.target,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "k": args.k,
        "summary": by_kind,
        "metrics": summarize_results(cases, runs),
        "runs": runs,
    }
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"Звіт: {out_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
