import argparse
import json
from pathlib import Path
from typing import Any

from app.advice import AdviceSearchService


CASES_PATH = Path(__file__).parent / "advice_cases.json"


def evaluate_cases(
    search: AdviceSearchService,
    cases: list[dict[str, Any]],
) -> tuple[float, list[dict[str, Any]]]:
    if not cases:
        raise ValueError("Набір запитів для оцінювання не може бути порожнім")

    hits = 0
    results = []
    for case in cases:
        retrieved_ids = [result.id for result in search.search(case["query"])]
        hit = case["expected_id"] in retrieved_ids[:3]
        hits += int(hit)
        results.append(
            {
                "id": case["id"],
                "expected_id": case["expected_id"],
                "retrieved_ids": retrieved_ids[:3],
                "hit": hit,
            }
        )
    return hits / len(cases), results


def main() -> int:
    parser = argparse.ArgumentParser(description="Оцінювання пошуку порад SignalCheck")
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--minimum-recall", type=float, default=0.8)
    args = parser.parse_args()
    if not 0 <= args.minimum_recall <= 1:
        raise SystemExit("--minimum-recall має бути в межах від 0 до 1")

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    recall_at_3, results = evaluate_cases(AdviceSearchService(), cases)
    for result in results:
        print(
            f"{'PASS' if result['hit'] else 'FAIL'} {result['id']}: "
            f"очікувано {result['expected_id']}, отримано {result['retrieved_ids']}"
        )
    print(f"\nRecall@3: {recall_at_3:.2f} ({sum(item['hit'] for item in results)}/{len(results)})")
    print(f"Ціль: {args.minimum_recall:.2f}")
    return 0 if recall_at_3 >= args.minimum_recall else 1


if __name__ == "__main__":
    raise SystemExit(main())
