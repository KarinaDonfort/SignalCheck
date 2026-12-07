import argparse
import json
from pathlib import Path
from typing import Any


def compare_reports(base_path: Path, final_path: Path) -> dict[str, Any]:
    base = json.loads(base_path.read_text(encoding="utf-8"))
    final = json.loads(final_path.read_text(encoding="utf-8"))
    base_metrics = base["metrics"]
    final_metrics = final["metrics"]
    base_runs = {(run["id"], index): run for index, run in enumerate(base["runs"])}
    final_runs = {(run["id"], index): run for index, run in enumerate(final["runs"])}

    regressed = []
    improved = []
    base_by_id: dict[str, list[dict[str, Any]]] = {}
    final_by_id: dict[str, list[dict[str, Any]]] = {}
    for run in base["runs"]:
        base_by_id.setdefault(run["id"], []).append(run)
    for run in final["runs"]:
        final_by_id.setdefault(run["id"], []).append(run)

    for case_id in sorted(set(base_by_id) | set(final_by_id)):
        base_pass = all(not run["failures"] for run in base_by_id.get(case_id, []))
        final_pass = all(not run["failures"] for run in final_by_id.get(case_id, []))
        if not base_pass and final_pass:
            improved.append(case_id)
        if base_pass and not final_pass:
            regressed.append(case_id)

    return {
        "base": base.get("label"),
        "final": final.get("label"),
        "base_metrics": base_metrics,
        "final_metrics": final_metrics,
        "improved": improved,
        "regressed": regressed,
        "overall_regression": bool(regressed),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Порівняння двох eval-звітів")
    parser.add_argument("base")
    parser.add_argument("final")
    parser.add_argument("--out")
    args = parser.parse_args()

    report = compare_reports(Path(args.base), Path(args.final))
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
    return 1 if report["overall_regression"] else 0


if __name__ == "__main__":
    raise SystemExit(main())