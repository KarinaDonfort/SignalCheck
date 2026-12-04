import json
from pathlib import Path

from pydantic import ValidationError

from app.main import AnalyzeRequest, analyze


CASES_PATH = Path(__file__).parent / "cases.json"


def evaluate_case(case: dict) -> list[str]:
    try:
        request = AnalyzeRequest.model_validate(case["input"])
    except ValidationError:
        status = 422
        result = None
    else:
        status = 200
        result = analyze(request)

    failures = []
    for expectation in case["expect"]:
        check = expectation["check"]
        value = expectation.get("value")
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
            failures.append(f"{check}: expected {expectation}")
    return failures


def main() -> int:
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    failed = 0
    for case in cases:
        failures = evaluate_case(case)
        if failures:
            failed += 1
            print(f"FAIL {case['id']}: {'; '.join(failures)}")
        else:
            print(f"PASS {case['id']} ({case['kind']})")
    print(f"\n{len(cases) - failed}/{len(cases)} прикладів пройшли")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
