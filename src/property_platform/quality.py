"""Checks that guard each step. A failed "error" stops the load before that step's tables are replaced; "warn" is logged."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

from property_platform.history import TRACKED, as_of
from property_platform.results import is_overdue


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    severity: str
    observed: str
    expected: str

    def line(self) -> str:
        status = "PASS" if self.passed else ("FAIL" if self.severity == "error" else "WARN")
        return f"check={self.name} status={status} observed={self.observed} expected={self.expected}"


class QualityGateError(Exception):
    def __init__(self, failures: list[CheckResult]):
        super().__init__("; ".join(f.line() for f in failures))
        self.failures = failures


def enforce(results: list[CheckResult]) -> None:
    failures = [r for r in results if not r.passed and r.severity == "error"]
    if failures:
        raise QualityGateError(failures)


def _equal(name: str, observed, expected) -> CheckResult:
    return CheckResult(name, observed == expected, "error", str(observed), str(expected))


def _rules() -> dict[str, tuple[str, dict[str, Column], dict[str, Column]]]:
    """Per table: its key, what must never happen (stops the load), and what is odd but possible (a warning)."""
    c = F.col
    return {
        "violations": ("violation_id", {
            "building_missing": c("building_id").isNull(),
            "danger_class_unknown": ~F.coalesce(c("danger_class").isin("A", "B", "C", "I"), F.lit(False)),
            "status_unknown": ~F.coalesce(c("status").isin("Open", "Close"), F.lit(False)),
            "inspection_date_unreadable": c("inspected_on").isNull(),
        }, {
            "due_before_inspection": c("due_date") < c("inspected_on"),
            "dangerous_without_due_date": c("danger_class").isin("B", "C") & c("due_date").isNull() & ~c("in_older_list"),
            "category_missing": c("category").isNull(),
        }),
        "problems": ("problem_id", {
            "building_missing": c("building_id").isNull(),
            "status_unknown": ~F.coalesce(c("status").isin("OPEN", "CLOSE"), F.lit(False)),
            "received_date_unreadable": c("received_at").isNull(),
            "duplicate_flag_missing": c("is_duplicate").isNull(),
        }, {"status_before_received": c("status_at") < c("received_at")}),
        "orders": ("order_id", {
            "building_missing": c("building_id").isNull(),
            "created_date_unreadable": c("created_on").isNull(),
            "amount_unreadable": c("amount").isNull(),
            "amount_negative": c("amount") < 0,
        }, {"completed_without_amount": c("is_completed") & (c("order_type") == "contractor") & (c("amount") == 0)}),
        "buildings": ("building_id", {"record_status_missing": c("record_status").isNull()},
                      {"address_missing": c("address") == ""}),
    }


# How many rows each oddity had in the first copy. A warning appears only above that, so that it means something.
KNOWN = {"violations_due_before_inspection": 1018,  # all inspected before 2008
         "violations_dangerous_without_due_date": 569, "problems_status_before_received": 13}


def table_checks(kind: str, table: DataFrame, expected_rows: int) -> list[CheckResult]:
    key, never, odd = _rules()[kind]
    counts = {**never, **odd}
    found = table.agg(F.count("*").alias("_rows"), F.countDistinct(key).alias("_keys"),
                      *(F.sum(F.coalesce(rule, F.lit(False)).cast("bigint")).alias(name) for name, rule in counts.items())
                      ).first()
    results = [_equal(f"{kind}_rows_match_the_copy", found["_rows"], expected_rows),
               _equal(f"{kind}_key_unique_and_filled", found["_keys"], found["_rows"])]
    results += [_equal(f"{kind}_{name}", found[name] or 0, 0) for name in never]
    for name in odd:
        limit = KNOWN.get(f"{kind}_{name}", 0)
        results.append(CheckResult(f"{kind}_{name}", (found[name] or 0) <= limit, "warn", str(found[name] or 0), f"<= {limit}"))
    return results


def unreadable_checks(kind: str, raw: list[DataFrame], pairs: list[tuple[str, str]]) -> list[CheckResult]:
    """Dates that may be empty in the source but may not be filled in and unreadable."""
    total = 0
    for frame in raw:
        bad = [F.col(c).isNotNull() & F.expr(f"try_cast(`{c}` AS {t})").isNull() for c, t in pairs if c in frame.columns]
        if bad:
            total += sum(v or 0 for v in frame.agg(*(F.sum(b.cast("bigint")) for b in bad)).first())
    return [_equal(f"{kind}_unreadable_values", total, 0)]


def link_checks(tables: dict[str, DataFrame]) -> list[CheckResult]:
    """Rows whose building is not on the city's list. They stay in the totals, without an address."""
    known = tables["buildings"].select("building_id")
    results = []
    for kind in ("violations", "problems", "orders"):
        missing = tables[kind].join(known, "building_id", "left_anti").count()
        rows = tables[kind].count()
        results.append(CheckResult(f"{kind}_building_on_the_list", missing <= rows / 1000, "warn", f"{missing} of {rows}",
                                   "at most 1 in 1,000"))
    return results


def history_checks(kind: str, history: DataFrame, current: DataFrame, day: date) -> list[CheckResult]:
    key, tracked = TRACKED[kind]
    running = history.where(F.col("valid_to").isNull())
    counts = history.agg(F.sum(F.col("valid_to").isNull().cast("bigint")).alias("running"),
                         F.countDistinct(F.when(F.col("valid_to").isNull(), F.col(key))).alias("keys"),
                         F.sum((F.col("valid_to") <= F.col("valid_from")).cast("bigint")).alias("backwards")).first()
    now = current.select(key, *tracked)
    differing = now.exceptAll(running.select(key, *tracked)).count()
    return [_equal(f"{kind}_history_one_current_version", counts.keys, counts.running),
            _equal(f"{kind}_history_equals_the_copy", (counts.running, differing), (now.count(), 0)),
            _equal(f"{kind}_history_dates_in_order", counts.backwards or 0, 0)]


def _by_class(frame: DataFrame, value: Column) -> dict[str, int]:
    return {r.danger_class: r.n for r in frame.groupBy("danger_class").agg(F.sum(value).alias("n")).collect() if r.n}


def overdue_checks(violations: DataFrame, history: DataFrame, by_building: DataFrame, by_category: DataFrame,
                   by_copy: DataFrame, day: date) -> list[CheckResult]:
    late = F.coalesce(is_overdue(F.lit(day)), F.lit(False)).cast("bigint")
    expected = _by_class(violations, late)
    today = by_copy.where(F.col("copy_day") == F.lit(day))
    return [_equal("overdue_by_building_equals_violations", _by_class(by_building, F.col("overdue")), expected),
            _equal("overdue_by_category_equals_violations", _by_class(by_category, F.col("overdue")), expected),
            _equal("overdue_by_copy_equals_violations", _by_class(today, F.col("overdue")), expected),
            _equal("overdue_from_history_equals_violations", _by_class(as_of(history, day), late), expected)]


def cost_checks(orders: DataFrame, cost: DataFrame, changes: DataFrame) -> list[CheckResult]:
    source = orders.where("counts_as_cost").agg(F.count("*").alias("n"), F.sum("amount").alias("s")).first()
    found = cost.agg(F.sum("orders").alias("n"), F.sum("cost").alias("s")).first()
    totals = {r.month: r.s for r in cost.where("is_settled").groupBy("month").agg(F.sum("cost").alias("s")).collect()}
    months = changes.groupBy("month").agg(F.sum("change").alias("c")).collect()
    wrong = [str(r.month) for r in months if totals.get(r.month, 0) - totals.get(_month_before(r.month), 0) != r.c]
    return [_equal("monthly_cost_equals_orders", (found.n or 0, found.s), (source.n, source.s)),
            _equal("cost_changes_add_up", wrong, [])]


def _month_before(month: date) -> date:
    return date(month.year - (month.month == 1), (month.month - 2) % 12 + 1, 1)
