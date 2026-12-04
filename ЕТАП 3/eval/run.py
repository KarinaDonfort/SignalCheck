import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from app.main import AnalyzeRequest, analyze, create_app
from app.providers.mock import MockProvider
from app.settings import Settings
from app.storage import MemoryStorage


CASES_PATH = Path(__file__).parent / "cases.json"


def evaluate_case(case: dict, target: str = "mock") -> list:
    failures = []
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
    return failures


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default="mock")
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--k", type=int, default=1)
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--label", default="v1-mock")
    parser.add_argument("--out")
    args = parser.parse_args()

    if args.target not in {"mock", "openai-compatible"}:
        raise SystemExit(f"Невідомий target: {args.target}")
    if args.target == "openai-compatible" and os.getenv("LIVE_TESTS") != "1":
        raise SystemExit("Live-прогон заблоковано: встановіть LIVE_TESTS=1")

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    runs = []
    for _ in range(args.k):
        for case in cases:
            failures = evaluate_case(case, args.target)
            runs.append({
                "id": case["id"],
                "kind": case["kind"],
                "failures": failures,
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
