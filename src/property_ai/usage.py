"""What the workspace uses in Databricks, what that is worth at list prices, and where it could use less.

    python -m property_ai.usage refresh

Reads Databricks' own billing records with your login and saves a summary to data/usage/usage.json for the web page.
The app's login can't read those records, and doesn't need to. The summary has no user names and no query text.
All figures are counted or calculated; no AI is used. Nothing here changes a setting.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median

from property_ai.clients import Warehouse

ROOT = Path(__file__).resolve().parents[2]
SUMMARY_FILE = ROOT / "data" / "usage" / "usage.json"
DAYS = 60
DAILY_JOB = "property-daily"
JOBS = (DAILY_JOB, "property-rebuild")
MIN_DAYS_FOR_JUMPS = 7      # a "normal" day needs at least this many earlier days
JUMP_FACTOR = 2.0
SHORTER_STOP_MINUTES = 5    # the shortest auto-stop offered on the Databricks settings page
MIN_SAVING_PCT = 10.0       # smaller savings aren't worth a suggestion

AREAS = {"SQL": "Database", "JOBS": "Jobs", "MODEL_SERVING": "AI model", "AI_GATEWAY": "AI model", "GENIE": "AI model",
         "DEFAULT_STORAGE": "Storage", "PREDICTIVE_OPTIMIZATION": "Table upkeep", "NETWORKING": "Network"}

_PERIOD = f"usage_date >= current_date() - INTERVAL {DAYS} DAYS"
QUERIES = {
    # One price applies at any moment, so the join can't repeat a record. `records` below proves it on every refresh.
    "billing": f"""
SELECT CAST(u.usage_date AS STRING) AS day, u.billing_origin_product AS product,
       COALESCE(u.usage_metadata.job_name, u.usage_metadata.endpoint_name, '') AS name,
       COALESCE(u.usage_metadata.job_run_id, '') AS run, u.usage_unit AS unit, u.usage_type AS kind,
       CAST(SUM(u.usage_quantity) AS DOUBLE) AS quantity,
       CAST(SUM(u.usage_quantity * p.pricing.effective_list.`default`) AS DOUBLE) AS cost,
       COUNT(*) AS records, COUNT_IF(p.sku_name IS NULL) AS unpriced
FROM system.billing.usage u LEFT JOIN system.billing.list_prices p
  ON u.sku_name = p.sku_name AND u.cloud = p.cloud AND u.usage_unit = p.usage_unit AND p.currency_code = 'USD'
 AND u.usage_start_time >= p.price_start_time AND (p.price_end_time IS NULL OR u.usage_start_time < p.price_end_time)
WHERE u.{_PERIOD} GROUP BY ALL""",
    "total": f"""
SELECT COUNT(*) AS records, CAST(MAX(usage_end_time) AS STRING) AS until,
       CAST(SUM(CASE WHEN billing_origin_product = 'SQL' THEN usage_quantity END) AS DOUBLE) AS database_units,
       CAST(MAX(CASE WHEN billing_origin_product = 'SQL' THEN usage_end_time END) AS STRING) AS database_until
FROM system.billing.usage WHERE {_PERIOD}""",
    "events": f"""
SELECT warehouse_id, event_type, CAST(unix_millis(event_time) AS DOUBLE) / 1000 AS at FROM system.compute.warehouse_events
WHERE event_time >= current_date() - INTERVAL {DAYS} DAYS ORDER BY event_time LIMIT 1000""",
    "warehouses": """
SELECT warehouse_id, MAX_BY(auto_stop_minutes, change_time) AS minutes, MAX_BY(warehouse_size, change_time) AS size
FROM system.compute.warehouses GROUP BY ALL""",
    # Queries less than a minute apart are joined here, so a busy day doesn't exceed the row limit.
    "queries": f"""
WITH q AS (SELECT compute.warehouse_id AS w, unix_millis(start_time) / 1000 AS s, unix_millis(end_time) / 1000 AS e
           FROM system.query.history WHERE compute.warehouse_id IS NOT NULL AND end_time IS NOT NULL
             AND start_time >= current_date() - INTERVAL {DAYS} DAYS),
     m AS (SELECT *, MAX(e) OVER (PARTITION BY w ORDER BY s, e
                                  ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING) AS last FROM q),
     g AS (SELECT *, SUM(CASE WHEN last IS NULL OR s > last + 60 THEN 1 ELSE 0 END)
                       OVER (PARTITION BY w ORDER BY s, e) AS block,
                  GREATEST(0, e - GREATEST(s, COALESCE(last, s))) AS busy FROM m)
SELECT w, CAST(MIN(s) AS DOUBLE) AS started, CAST(MAX(e) AS DOUBLE) AS ended, CAST(SUM(busy) AS DOUBLE) AS busy,
       COUNT(*) AS n
FROM g GROUP BY w, block ORDER BY started LIMIT 1000""",
    "ai": f"""
SELECT CAST(to_date(u.request_time) AS STRING) AS day, COALESCE(s.endpoint_name, 'other') AS model, COUNT(*) AS requests,
       COALESCE(SUM(u.input_token_count + u.output_token_count), 0) AS tokens, COUNT_IF(u.status_code = 429) AS refused
FROM system.serving.endpoint_usage u
LEFT JOIN (SELECT served_entity_id, MAX(endpoint_name) AS endpoint_name FROM system.serving.served_entities GROUP BY ALL) s
  USING (served_entity_id)
WHERE u.request_time >= current_date() - INTERVAL {DAYS} DAYS GROUP BY ALL ORDER BY 1, 2""",
    "runs": f"""
SELECT run_id AS run, MAX_BY(result_state, period_end_time) AS result,
       CAST(MAX(unix_millis(period_end_time)) - MIN(unix_millis(period_start_time)) AS DOUBLE) / 60000 AS minutes
FROM system.lakeflow.job_run_timeline WHERE period_start_time >= current_date() - INTERVAL {DAYS} DAYS GROUP BY ALL""",
}

Period = tuple[float, float]


def merge(periods: list[Period]) -> list[Period]:
    """Join periods that touch or overlap, so no second is counted twice."""
    joined: list[Period] = []
    for start, end in sorted(periods):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def seconds(periods: list[Period]) -> float:
    return sum(end - start for start, end in periods)


def running_periods(events: list[dict], until: float) -> list[Period]:
    """When the database was on, from its start and stop events. One that is still on counts up to `until`."""
    periods, started = [], None
    for event in sorted(events, key=lambda e: e["at"]):
        if event["event_type"] in ("STARTING", "RUNNING", "SCALED_UP") and started is None:
            started = event["at"]
        elif event["event_type"] == "STOPPED" and started is not None:
            periods.append((started, event["at"]))
            started = None
    if started is not None and started < until:
        periods.append((started, until))
    return [(start, min(end, until)) for start, end in periods if start < until]


def on_time(queries: list[Period], stop_after_minutes: float, until: float) -> list[Period]:
    """When the database would be on if it stopped this long after the last query."""
    wait = stop_after_minutes * 60
    return merge([(start, min(end + wait, until)) for start, end in queries if start < until])


def _clean(name: str) -> str:
    return re.sub(r"^\[dev [^\]]+\] ", "", name)


def _database(raw: dict, price_per_unit: float) -> dict | None:
    """How long the database was on, how long it worked, and what a shorter auto-stop would have saved."""
    total = raw["total"][0]
    if not raw["queries"] or not total["database_until"] or not raw["warehouses"]:
        return None
    if len({q["w"] for q in raw["queries"]}) > 1:  # each would need its own calculation
        return None
    # Billing arrives hours late. Compare only the time it covers.
    until = datetime.fromisoformat(total["database_until"].replace("Z", "+00:00")).timestamp()
    settings = next((w for w in raw["warehouses"] if w["warehouse_id"] == raw["queries"][0]["w"]), None)
    if settings is None or not settings["minutes"]:
        return None
    queries = [q for q in raw["queries"] if q["started"] < until]
    periods = [(q["started"], q["ended"]) for q in queries]
    actual = running_periods(raw["events"], until)
    if not actual or not periods:
        return None
    now = on_time(periods, settings["minutes"], until)
    shorter = on_time(periods, SHORTER_STOP_MINUTES, until)
    hours = seconds(actual) / 3600
    units_per_hour = total["database_units"] / hours
    saved = max(0.0, 1 - seconds(shorter) / seconds(now))
    return {"size": settings["size"], "stop_after_minutes": settings["minutes"], "hours_on": round(hours, 3),
            "hours_working": round(sum(q["busy"] for q in queries) / 3600, 3), "starts": len(actual),
            "units_per_hour": round(units_per_hour, 3), "cost_per_hour": round(units_per_hour * price_per_unit, 4),
            "calculated_hours_on": round(seconds(now) / 3600, 3), "shorter_stop_minutes": SHORTER_STOP_MINUTES,
            "shorter_hours_on": round(seconds(shorter) / 3600, 3), "extra_starts": len(shorter) - len(now),
            "saved_pct": round(100 * saved, 1)}


def summarize(raw: dict[str, list[dict]], now: datetime) -> dict:
    """Turn the records into the figures the page shows. Raises ValueError if they don't add up."""
    billing, total = raw["billing"], raw["total"][0]
    if sum(row["records"] for row in billing) != total["records"]:
        raise ValueError("The priced records don't match the billing records, so no summary was saved.")
    costs: dict[tuple, float] = defaultdict(float)
    for row in billing:
        area = AREAS.get(row["product"], "Other")
        costs[(row["day"], area, _clean(row["name"]) if area in ("Jobs", "AI model") else "")] += row["cost"] or 0.0
    results = {r["run"]: r for r in raw["runs"]}
    runs: dict[str, dict] = {}
    for row in billing:
        if row["product"] == "JOBS" and row["run"]:
            known = results.get(row["run"], {})
            run = runs.setdefault(row["run"], {"job": _clean(row["name"]), "day": row["day"], "cost": 0.0,
                                               "result": known.get("result"),
                                               "minutes": round(known.get("minutes") or 0, 1)})
            run["cost"] += row["cost"] or 0.0
            run["day"] = min(run["day"], row["day"])
    database_cost = sum(r["cost"] or 0 for r in billing if r["product"] == "SQL")
    price = database_cost / total["database_units"] if total["database_units"] else 0.0
    # Tokens are only compared with days that are billed; the newest days have requests but no bill yet.
    model_cost, model_tokens = defaultdict(float), defaultdict(int)
    for row in billing:
        if row["product"] == "MODEL_SERVING":
            model_cost[(row["day"], row["name"])] += row["cost"] or 0.0
    for row in raw["ai"]:
        model_tokens[(row["day"], row["model"])] += row["tokens"]
    per_million = {}
    for model in {m for _, m in model_cost}:
        days = [d for d, m in model_cost if m == model]
        if tokens := sum(model_tokens[(d, model)] for d in days):
            per_million[model] = round(1e6 * sum(model_cost[(d, model)] for d in days) / tokens, 4)
    return {"refreshed_at": now.isoformat(timespec="seconds"), "billed_until": total["until"],
            "unpriced_records": sum(row["unpriced"] for row in billing),
            "costs": [{"day": d, "area": a, "name": n, "cost": round(c, 6)} for (d, a, n), c in sorted(costs.items())],
            "job_runs": sorted(({**r, "cost": round(r["cost"], 6)} for r in runs.values()), key=lambda r: r["day"]),
            "ai": raw["ai"], "model_price_per_million_tokens": per_million, "database": _database(raw, price)}


def jumps(costs: list[dict]) -> list[dict] | None:
    """Days that cost over twice a normal day so far, or None while there are too few days to say what is normal."""
    by_day: dict[str, float] = defaultdict(float)
    for row in costs:
        by_day[row["day"]] += row["cost"]
    days = sorted(by_day)
    if len(days) <= MIN_DAYS_FOR_JUMPS:
        return None
    found = []
    for i in range(MIN_DAYS_FOR_JUMPS, len(days)):
        normal = median(by_day[d] for d in days[:i][-30:])
        if by_day[days[i]] > JUMP_FACTOR * normal:
            found.append({"day": days[i], "cost": by_day[days[i]], "normal": normal})
    return found


def _time(hours: float) -> str:
    return f"{hours:.1f} hours" if hours >= 1 else f"{60 * hours:.0f} minutes"


def suggestions(summary: dict) -> list[dict]:
    """Ways to use less, each with the figures it rests on. Rules, not AI."""
    found, database = [], summary["database"]
    if database and database["stop_after_minutes"] > SHORTER_STOP_MINUTES and database["saved_pct"] >= MIN_SAVING_PCT:
        spent = sum(r["cost"] for r in summary["costs"] if r["area"] == "Database")
        found.append({
            "title": f"Let the database stop after {SHORTER_STOP_MINUTES} minutes instead of "
                     f"{database['stop_after_minutes']}",
            "saving": spent * database["saved_pct"] / 100,
            "why": f"It was on for {_time(database['hours_on'])} but worked for only {_time(database['hours_working'])}. "
                   f"With the same queries, a shorter wait would have cut its running time by "
                   f"about {database['saved_pct']:.0f}%.",
            "catch": f"It would have started {database['extra_starts']} more times, and the first question after a pause "
                     "waits for the start.",
            "how": "This needs a paid account: Databricks doesn't let free accounts edit the database. There, open SQL "
                   "Warehouses, choose the warehouse, select Edit and change Auto stop."})
    failed = [r for r in summary["job_runs"] if r["result"] not in (None, "SUCCEEDED")]
    spent, lost = sum(r["cost"] for r in summary["job_runs"]), sum(r["cost"] for r in failed)
    if spent and 100 * lost / spent >= MIN_SAVING_PCT:
        found.append({
            "title": "Look at the job runs that failed", "saving": lost,
            "why": f"{len(failed)} of {len(summary['job_runs'])} runs failed. They made up {100 * lost / spent:.0f}% of the "
                   "cost of jobs.",
            "catch": "Failures caused on purpose for a test are included, because the records don't mark them.",
            "how": "Open Failed runs in this app to see why each one failed."})
    return found


def monthly_estimate(summary: dict, *, days: int, visits: int, minutes: int, questions: int, tokens_per_question: int,
                     loads: int, stop_after: int, model: str | None) -> list[dict]:
    """What a month like this would cost at list prices, item by item. `cost` is None where the records can't say."""
    database = summary["database"]
    hours = min(24.0, visits * (minutes + stop_after) / 60) * days
    load_costs = [r["cost"] for r in summary["job_runs"] if r["job"] == DAILY_JOB and r["result"] == "SUCCEEDED"]
    price = summary["model_price_per_million_tokens"].get(model)
    asked = visits * questions * days
    background = defaultdict(float)
    for row in summary["costs"]:
        if row["area"] in ("Storage", "Table upkeep", "Network", "Other"):
            background[row["day"]] += row["cost"]
    billed_days = {row["day"] for row in summary["costs"]}
    return [
        {"item": "Database", "basis": f"{hours:.0f} hours on",
         "cost": hours * database["cost_per_hour"] if database else None},
        {"item": "Daily load", "basis": f"{loads * days} runs",
         "cost": median(load_costs) * loads * days if load_costs else None},
        {"item": "AI model", "basis": f"{asked:,} questions",
         "cost": asked * tokens_per_question * price / 1e6 if price is not None else None},
        {"item": "Storage and upkeep", "basis": "30 days, as recorded so far",
         "cost": 30 * sum(background.values()) / len(billed_days) if billed_days else None}]


def main_model(summary: dict) -> str | None:
    """The model used most, among those with a known price."""
    used: dict[str, int] = defaultdict(int)
    for row in summary["ai"]:
        if row["model"] in summary["model_price_per_million_tokens"]:
            used[row["model"]] += row["tokens"]
    return max(used, key=used.get) if used else None


def pages(audit_file: Path) -> list[dict]:
    """Requests and tokens per page of the web app, from its own log."""
    names = {"documents": "Project documents", "diagnosis": "Failed runs"}
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    if audit_file.exists():
        for line in audit_file.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            total = totals[names.get(record["kind"], record["kind"]) if "kind" in record else "Ask your data"]
            total[0] += 1
            total[1] += record.get("tokens") or 0
    return [{"page": page, "requests": n, "tokens": t} for page, (n, t) in sorted(totals.items(), key=lambda i: -i[1][1])]


def refresh(warehouse: Warehouse, path: Path = SUMMARY_FILE) -> dict:
    def fetch(name: str) -> list[dict]:
        result = warehouse.run(QUERIES[name])
        if len(result.rows) >= 1000:
            raise ValueError(f"Too many records in '{name}' for one summary. Lower DAYS in usage.py.")
        return [dict(zip(result.columns, row, strict=True)) for row in result.rows]
    with ThreadPoolExecutor(4) as pool:
        raw = dict(zip(QUERIES, pool.map(fetch, QUERIES), strict=True))
    summary = summarize(raw, datetime.now(UTC))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def is_old(summary: dict, today: date) -> bool:
    return today - datetime.fromisoformat(summary["refreshed_at"]).date() > timedelta(days=2)


def main() -> int:
    from property_ai.clients import DatabricksWarehouse, workspace_client
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["refresh"])
    parser.parse_args()
    summary = refresh(DatabricksWarehouse(workspace_client()))
    print(f"Saved. ${sum(r['cost'] for r in summary['costs']):.2f} at list prices, billed until {summary['billed_until']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
