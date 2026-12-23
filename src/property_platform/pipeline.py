"""Load one downloaded copy: clean tables, then history, then results. Each step is published only after its checks pass."""

from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession

from property_platform import clean, config, download, history, quality, results, storage
from property_platform.config import Settings
from property_platform.sources import SOURCES

LOGGER = logging.getLogger(__name__)
SILVER = {"violations": config.VIOLATIONS, "problems": config.PROBLEMS, "orders": config.ORDERS,
          "buildings": config.BUILDINGS}
HISTORY = {"violations": config.VIOLATION_HISTORY, "problems": config.PROBLEM_HISTORY, "orders": config.ORDER_HISTORY}
FROM = {"violations": ("violations", "older_open_violations"), "problems": ("problems",),
        "orders": ("contractor_orders", "handyman_orders"), "buildings": ("buildings",)}
READABLE = {
    "violations": [(c, "date") for c in ("originalcorrectbydate", "newcorrectbydate", "certifieddate", "currentstatusdate")],
    "problems": [("problem_status_date", "timestamp")],
    "orders": [("omoawarddate", "date"), ("netchangeorders", "decimal(12,2)")],
    "buildings": [(c, "int") for c in ("legalstories", "legalclassa", "legalclassb")]}


@dataclass
class RunReport:
    run_id: str
    copy_day: str
    started_at: str
    status: str = "running"
    failed_stage: str | None = None
    error: str | None = None
    stage_seconds: dict[str, float] = field(default_factory=dict)
    row_counts: dict[str, int] = field(default_factory=dict)
    checks: list[str] = field(default_factory=list)
    finished_at: str | None = None


def new_report(day: str) -> RunReport:
    now = datetime.now(UTC)
    return RunReport(now.strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex[:6], day, now.isoformat())


def log_checks(report: RunReport, found: list[quality.CheckResult]) -> None:
    for result in found:
        report.checks.append(result.line())
        log = LOGGER.info if result.passed else (LOGGER.error if result.severity == "error" else LOGGER.warning)
        log("run=%s %s", report.run_id, result.line())


def log_failure(report: RunReport, stage: str, error: Exception) -> None:
    report.status, report.failed_stage = "failed", stage
    report.error = f"{type(error).__name__}: {str(error).split('JVM stacktrace:')[0]}"[:2000]
    LOGGER.error("run=%s stage=%s status=failed error=%s", report.run_id, stage, report.error)


def loaded_days(spark: SparkSession, settings: Settings) -> list[date]:
    if not storage.table_exists(spark, settings, config.COPIES):
        return []
    rows = storage.read_table(spark, settings, config.COPIES).select("copy_day").distinct().collect()
    return sorted(date.fromisoformat(str(r.copy_day)) for r in rows)


def _write_loaded_days(spark: SparkSession, settings: Settings, days: list[date]) -> None:
    listed = ", ".join(f"DATE'{day}'" for day in days) or "CAST(NULL AS DATE)"
    storage.write_table(spark.sql(f"SELECT copy_day FROM (SELECT explode(array({listed})) AS copy_day) "
                                  "WHERE copy_day IS NOT NULL"), settings, config.COPIES)


def catch_up(spark: SparkSession, settings: Settings, rebuild: bool = False) -> list[RunReport]:
    """Load every finished copy that isn't loaded yet, oldest first. With none waiting, load the newest one again.

    `rebuild` starts over from the first copy, for example after a rule has changed.
    """
    copies = download.finished(Path(settings.raw_dir))
    if not copies:
        raise FileNotFoundError("There is no finished copy to load.")
    loaded = [] if rebuild else loaded_days(spark, settings)
    waiting = [day for day in copies if not loaded or date.fromisoformat(day) > loaded[-1]] or copies[-1:]
    return [load(spark, settings, day, start_over=rebuild and number == 0) for number, day in enumerate(waiting)]


def load(spark: SparkSession, settings: Settings, day: str, start_over: bool = False) -> RunReport:
    """Loading the newest copy again gives the same result. An older one is refused: history only moves forward."""
    report = new_report(day)
    copy_day, folder, stage = download.as_date(day), Path(settings.raw_dir, day), "start"

    @contextmanager
    def timed(name: str):
        nonlocal stage
        stage, start = name, time.perf_counter()
        yield
        report.stage_seconds[name] = round(time.perf_counter() - start, 1)
        LOGGER.info("run=%s stage=%s status=ok seconds=%s", report.run_id, name, report.stage_seconds[name])

    def gate(found: list[quality.CheckResult]) -> None:
        log_checks(report, found)
        quality.enforce(found)

    def publish(tables: dict[str, DataFrame]) -> None:
        for name, table in tables.items():
            report.row_counts[name] = storage.write_table(table, settings, name)

    try:
        with timed("copy"):
            days = [] if start_over else loaded_days(spark, settings)
            if days and copy_day < days[-1]:
                raise ValueError(f"The copy of {days[-1]} is already loaded. An older one ({day}) can't be added after it.")
            wrong = download.check(day, Path(settings.raw_dir))
            if wrong:
                raise ValueError(f"The copy of {day} is damaged: {'; '.join(wrong[:5])}")
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            rows = {name: source["rows"] for name, source in manifest["sources"].items()}

        with timed("clean"):
            raw = {name: clean.read_source(spark, folder, name) for name in SOURCES}
            tables = {"violations": clean.violations(raw["violations"], raw["older_open_violations"]),
                      "problems": clean.problems(raw["problems"]),
                      "orders": clean.repair_orders(raw["contractor_orders"], raw["handyman_orders"]),
                      "buildings": clean.buildings(raw["buildings"])}
            tables = {kind: storage.cache(table, settings) for kind, table in tables.items()}
            found = []
            for kind, table in tables.items():
                found += quality.table_checks(kind, table, sum(rows[s] for s in FROM[kind]))
                found += quality.unreadable_checks(kind, [raw[s] for s in FROM[kind]], READABLE[kind])
            gate(found + quality.link_checks(tables))
            publish({SILVER[kind]: table for kind, table in tables.items()})
            tables = {kind: storage.published(table, settings, SILVER[kind]) for kind, table in tables.items()}

        with timed("history"):
            versions, found = {}, []
            for kind, name in HISTORY.items():
                old = storage.read_table(spark, settings, name) if days else None
                versions[kind] = storage.cache(history.apply_copy(old, tables[kind], kind, copy_day), settings)
                found += quality.history_checks(kind, versions[kind], tables[kind], copy_day)
            gate(found)
            if not days:  # from here until the end no copy counts as loaded, so a crash can't leave a list that is wrong
                _write_loaded_days(spark, settings, [])
            publish({HISTORY[kind]: table for kind, table in versions.items()})
            versions = {kind: storage.published(table, settings, HISTORY[kind]) for kind, table in versions.items()}

        with timed("results"):
            days = sorted({*days, copy_day})
            by_building = results.overdue_by_building(tables["violations"], tables["buildings"], copy_day)
            by_category = results.overdue_by_category(tables["violations"], copy_day)
            by_copy = results.overdue_by_copy(versions["violations"], days)
            cost = storage.cache(results.monthly_cost(tables["orders"], tables["buildings"], copy_day), settings)
            changes = results.cost_changes(cost)
            gate(quality.overdue_checks(tables["violations"], versions["violations"], by_building, by_category, by_copy,
                                        copy_day) + quality.cost_checks(tables["orders"], cost, changes))
            publish({config.OVERDUE_BY_BUILDING: by_building, config.OVERDUE_BY_CATEGORY: by_category,
                     config.OVERDUE_BY_COPY: by_copy, config.MONTHLY_COST: cost, config.COST_CHANGES: changes,
                     config.VIOLATION_CHANGES: results.violation_changes(versions["violations"], days[0])})
            for table in (*tables.values(), *versions.values(), cost):
                storage.release(table, settings)
        _write_loaded_days(spark, settings, days)
        report.status = "succeeded"
    except Exception as error:  # recorded, then raised again so that the run fails visibly
        log_failure(report, stage, error)
        raise
    finally:
        record(spark, settings, report)
    return report


def record(spark: SparkSession, settings: Settings, report: RunReport) -> None:
    """A problem with the run log must not hide the load's own result."""
    report.finished_at = datetime.now(UTC).isoformat()
    try:
        row = {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in asdict(report).items()}
        storage.append_records(spark, settings, config.RUNS, [row], ", ".join(f"{name} string" for name in row))
    except Exception:  # noqa: BLE001
        LOGGER.exception("run=%s stage=run_log status=failed", report.run_id)
