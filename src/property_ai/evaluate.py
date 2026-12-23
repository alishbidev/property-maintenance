"""Score the assistant against questions with known answers.

    python -m property_ai.evaluate --split test --out evals/results/<name>.json

Expected figures come from reference SQL run on the same warehouse, not from numbers typed by hand.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from property_ai.clients import DEFAULT_MODEL, TABLES_IN, DatabricksChat, DatabricksWarehouse, data_facts, workspace_client
from property_ai.engine import Answer, PropertyAssistant

CASES = Path(__file__).resolve().parents[2] / "evals" / "questions.json"


def _same(expected, actual, tolerance: float = 0.0051) -> bool:
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(expected - actual) <= max(tolerance, abs(expected) * 1e-6)
    return str(expected).strip().lower() == str(actual).strip().lower()


def matches(expected: list[list], actual: list[list], mode: str, tolerance: float = 0.0051) -> bool:
    if mode == "values":
        cells = [cell for row in actual for cell in row]
        return all(any(_same(value, cell, tolerance) for cell in cells) for row in expected for value in row)
    if mode == "rows" and len(expected) != len(actual):
        return False
    left = list(actual)
    for row in expected:
        hit = next((r for r in left if all(any(_same(value, cell, tolerance) for cell in r) for value in row)), None)
        if hit is None:
            return False
        left.remove(hit)
    return True


def score(case: dict, answer: Answer, reference: list[list] | None) -> tuple[bool, str]:
    accepted = {"unsupported": {"unsupported", "blocked"}}.get(case["expect"], {case["expect"]})
    if answer.status not in accepted:
        return False, f"expected {case['expect']}, got {answer.status}"
    if case["expect"] != "answered":
        return True, ""
    if not matches(reference or [], answer.rows, case["match"], case.get("tolerance", 0.0051)):
        return False, f"wrong result: expected {str(reference)[:200]}, got {str(answer.rows)[:200]}"
    if case.get("must_warn") and not any(case["must_warn"] in w for w in answer.warnings):
        return False, f"missing the warning about {case['must_warn']}"
    return True, ""


def run(split: str, model: str, workers: int = 4) -> dict:
    client = workspace_client()
    warehouse = DatabricksWarehouse(client)
    facts = data_facts(warehouse)  # also starts the warehouse, so its start-up is not counted as answer time
    assistant = PropertyAssistant(DatabricksChat(client, model), warehouse, facts)
    cases = [c for c in json.loads(CASES.read_text(encoding="utf-8"))["cases"] if c["split"] == split]

    def one(case: dict) -> dict:
        reference = None
        if "reference_sql" in case:
            sql = case["reference_sql"].replace("FROM gold_", f"FROM {TABLES_IN}.gold_")
            reference = warehouse.run(sql).rows
        answer = assistant.ask(case["question"])
        passed, reason = score(case, answer, reference)
        return {"id": case["id"], "question": case["question"], "expect": case["expect"], "passed": passed,
                "reason": reason, "status": answer.status, "text": answer.text, "sql": answer.sql,
                "summary_checked": answer.summary_checked, "seconds": answer.seconds, "tokens": answer.tokens,
                "attempts": answer.attempts}

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, cases))
    seconds = sorted(r["seconds"] for r in results)
    by_kind = Counter((r["expect"], r["passed"]) for r in results)
    return {"at": datetime.now(UTC).isoformat(timespec="seconds"), "split": split, "model": model, "copy_day": str(facts.copy_day),
            "passed": sum(r["passed"] for r in results), "total": len(results),
            "by_expected": {k: f"{by_kind[k, True]}/{by_kind[k, True] + by_kind[k, False]}"
                            for k in sorted({r["expect"] for r in results})},
            "summaries_verified": f"{sum(r['summary_checked'] for r in results)}/"
                                  f"{sum(r['status'] == 'answered' for r in results)}",
            "median_seconds": median(seconds), "max_seconds": seconds[-1], "tokens": sum(r["tokens"] for r in results),
            "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=["dev", "test", "test2"], default="dev")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = run(args.split, args.model, args.workers)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}, ensure_ascii=False))
    for r in report["results"]:
        if not r["passed"]:
            print(f"FAIL {r['id']} {r['question']!r}: {r['reason']}\n     sql: {' '.join((r['sql'] or '').split())[:300]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
