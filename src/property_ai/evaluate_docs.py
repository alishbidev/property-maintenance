"""Score the documentation page on questions with known answers, and on questions the documents can't answer.

    python -m property_ai.evaluate_docs --split test --out evals/results/<name>.json

An answer passes if it contains the expected facts and cites a document that holds them. A question the documents
don't cover passes only if the page says so.
"""

from __future__ import annotations

import argparse
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

from property_ai.clients import DEFAULT_MODEL, DatabricksChat, workspace_client
from property_ai.docs_answers import PASSAGES, DocsAnswer, DocsAssistant
from property_ai.docs_search import DocsIndex, load_sections

CASES = Path(__file__).resolve().parents[2] / "evals" / "docs_cases.json"


def load_cases(split: str) -> list[dict]:
    return [case for case in json.loads(CASES.read_text(encoding="utf-8")) if case["split"] == split]


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


def passed(case: dict, answer: DocsAnswer) -> bool:
    if case.get("or_not_covered") and answer.status == "not_covered":
        return True
    if not case["source"]:
        allowed = case.get("allowed_answer")
        return answer.status == "not_covered" or bool(answer.status == "answered" and allowed and _has(allowed, answer.text))
    return (answer.status == "answered" and all(_has(fact, answer.text) for fact in case["facts"])
            and any(source.path in case["source"] for source in answer.sources))


def run(split: str, model) -> dict:
    index = DocsIndex(load_sections())
    assistant = DocsAssistant(model, index)
    cases = load_cases(split)
    with ThreadPoolExecutor(4) as pool:  # calls to the model are spaced out by the client
        answers = list(pool.map(lambda case: assistant.ask(case["question"]), cases))
    results = []
    for case, answer in zip(cases, answers, strict=True):
        found = {s.path for s in index.search(case["question"], PASSAGES)}
        results.append({"id": case["id"], "question": case["question"], "covered": bool(case["source"]),
                        "passed": passed(case, answer), "status": answer.status, "answer": answer.text,
                        "sources": [s.model_dump(include={"label", "path", "quote"}) for s in answer.sources],
                        "source_found": bool(found & set(case["source"])) if case["source"] else None,
                        "attempts": answer.attempts, "seconds": answer.seconds, "tokens": answer.tokens})

    def tally(rows, key="passed"):
        return f"{sum(bool(r[key]) for r in rows)}/{len(rows)}"
    covered, uncovered = [r for r in results if r["covered"]], [r for r in results if not r["covered"]]
    return {"at": datetime.now(UTC).isoformat(timespec="seconds"), "split": split, "model": model.name,
            "passed": tally(results), "covered": tally(covered), "not_covered": tally(uncovered),
            "search_found_the_document": tally(covered, "source_found"),
            "median_seconds": median(r["seconds"] for r in results), "tokens": sum(r["tokens"] for r in results),
            "results": results}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", default="dev")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    report = run(args.split, DatabricksChat(workspace_client(), args.model))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps({k: v for k, v in report.items() if k != "results"}))
    for r in report["results"]:
        print(f"{'ok  ' if r['passed'] else 'FAIL'} {r['id']} [{r['status']}] {r['question']}\n       {r['answer']}")
        for source in r["sources"]:
            print(f"       - {source['label']}: {source['quote'][:160]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
