import argparse
import json
from pathlib import Path
from typing import Any

from app.advice import AdviceDocument, AdviceSearchService, TextEncoder


CASES_PATH = Path(__file__).parent / "advice_cases.json"


def replay_search(
    cases: list[dict[str, Any]],
) -> dict[str, Any]:
    class ReplayEncoder(TextEncoder):
        def embed(self, texts: list[str]) -> list[list[float]]:
            vectors: list[list[float]] = []
            for text in texts:
                if "оплат" in text.lower():
                    vectors.append([1.0, 0.0])
                elif "код" in text.lower():
                    vectors.append([0.0, 1.0])
                else:
                    vectors.append([0.5, 0.5])
            return vectors

    documents = [
        AdviceDocument(
            id="payment-link",
            title="Безпечна оплата",
            summary="Не передавай коди покупцю.",
            source_name="НБУ",
            source_url="https://example.org/payment",
        ),
        AdviceDocument(
            id="sms-code",
            title="Захист SMS-коду",
            summary="Не передавай одноразовий код.",
            source_name="НБУ",
            source_url="https://example.org/sms-code",
        ),
    ]
    search = AdviceSearchService(
        documents,
        ReplayEncoder,
        cache_ttl_s=300,
    )
    rows: list[dict[str, Any]] = []

    for case in cases:
        uncached, uncached_cached = search.search_with_cache(case["query"], bypass_cache=True)
        cached, cached_before = search.search_with_cache(case["query"])
        replayed, replayed_cached = search.search_with_cache(case["query"])

        uncached_ids = [item.id for item in uncached]
        cached_ids = [item.id for item in cached]
        replayed_ids = [item.id for item in replayed]
        rows.append(
            {
                "id": case["id"],
                "same_uncached_vs_cache_bypass": uncached_ids == cached_ids,
                "same_uncached_vs_cached": uncached_ids == replayed_ids,
                "uncached_cached_flag": uncached_cached,
                "bypass_cached_flag": cached_before,
                "cache_hit_flag": replayed_cached,
                "retrieved_ids": replayed_ids,
                "expected_id": case["expected_id"],
            }
        )

    comparable = sum(row["same_uncached_vs_cached"] for row in rows)
    return {
        "cases": len(rows),
        "cache_parity": comparable,
        "all_cache_results_match": comparable == len(rows),
        "rows": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Replay advice-search cases to compare bypassed and cached results."
    )
    parser.add_argument("--cases", default=str(CASES_PATH))
    parser.add_argument("--out")
    args = parser.parse_args()

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    report = replay_search(cases)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    return 0 if report["all_cache_results_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
