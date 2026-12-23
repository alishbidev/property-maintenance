"""Score the failure explainer against failures whose true cause is known because we caused them.

    python -m property_ai.evaluate_diagnosis --split test --out evals/results/<name>.json
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from property_ai.clients import DEFAULT_MODEL, DatabricksChat, workspace_client
from property_ai.diagnose import diagnose
from property_ai.evidence import Evidence

FAILURES = Path(__file__).resolve().parents[2] / "evals" / "failures"


def load_cases(split: str | None = None) -> list[dict]:
    cases = [case for path in sorted(FAILURES.glob("*.json")) for case in json.loads(path.read_text(encoding="utf-8"))]
    return [case for case in cases if split in (None, case["split"])]


def run(split: str, model) -> dict:
    results = []
    for case in load_cases(split):
        found = diagnose(Evidence(**case["evidence"]), model)
        results.append({"id": case["id"], "source": case["source"], "true_cause": case["cause"], "found_cause": found.cause,
                        "passed": found.cause == case["cause"], "decided_by": found.decided_by,
                        "explanation": found.explanation, "evidence": found.evidence, "seconds": found.seconds,
                        "tokens": found.tokens})

    def tally(rows):
        return f"{sum(r['passed'] for r in rows)}/{len(rows)}"
    by_ai = [r for r in results if r["decided_by"] != "quality check"]
    return {"at": datetime.now(UTC).isoformat(timespec="seconds"), "split": split, "model": model.name,
            "passed": tally(results), "decided_by_quality_check": tally([r for r in results if r not in by_ai]),
            "decided_by_ai": tally(by_ai),
            "wrong_cause_instead_of_unknown": sum(not r["passed"] and r["found_cause"] != "unknown" for r in results),
            "median_seconds": median(r["seconds"] for r in results), "tokens": sum(r["tokens"] for r in results),
            "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=["dev", "test", "test2"], default="dev")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = run(args.split, DatabricksChat(workspace_client(), args.model))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}))
    for r in report["results"]:
        print(f"{'ok  ' if r['passed'] else 'FAIL'} {r['id']} true={r['true_cause']} found={r['found_cause']} "
              f"[{r['decided_by']}] {r['explanation']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
