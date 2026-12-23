"""Overdue repairs and repair cost. The rules come from docs/DATA_REPORT.md."""

from __future__ import annotations

from datetime import date

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F

from property_platform.clean import DEMOLITION
from property_platform.config import DUE_SOON_DAYS, SETTLING_MONTHS

UNKNOWN = "unknown"


def _count(condition: Column) -> Column:
    return F.sum(F.coalesce(condition, F.lit(False)).cast("bigint"))


def _open() -> Column:
    return F.col("status") == "Open"


def is_overdue(day: Column) -> Column:
    return _open() & (F.col("due_date") < day)


def _overdue_figures(day: date) -> list[Column]:
    today = F.lit(day)
    overdue = is_overdue(today)
    soon = _open() & (F.col("due_date") >= today) & (F.col("due_date") < F.date_add(today, DUE_SOON_DAYS))
    return [_count(overdue).alias("overdue"), _count(overdue & F.col("owner_reported_on").isNotNull())
            .alias("overdue_owner_reported"), _count(soon).alias("due_soon"),
            F.min(F.when(overdue, F.col("due_date"))).alias("oldest_due_date")]


def overdue_by_building(violations: DataFrame, buildings: DataFrame, day: date) -> DataFrame:
    """One row per building and danger level. A building missing from the city's list has no address."""
    found = (violations.groupBy("building_id", "danger_class").agg(*_overdue_figures(day))
             .where((F.col("overdue") > 0) | (F.col("due_soon") > 0)))
    places = buildings.select("building_id", "address", "zip", "community_board", "homes", "lifecycle")
    return found.join(places, "building_id", "left").withColumn("copy_day", F.lit(day))


def overdue_by_category(violations: DataFrame, day: date) -> DataFrame:
    return (violations.groupBy(F.coalesce("category", F.lit(UNKNOWN)).alias("category"), "danger_class")
            .agg(*_overdue_figures(day)).where((F.col("overdue") > 0) | (F.col("due_soon") > 0))
            .withColumn("copy_day", F.lit(day)))


def _days(history: DataFrame, days: list[date]) -> DataFrame:
    return history.sparkSession.range(1).select(F.explode(F.array(*(F.lit(d) for d in days))).alias("copy_day"))


def overdue_by_copy(history: DataFrame, days: list[date]) -> DataFrame:
    """The overdue total at every copy, each with the statuses and due dates known at that time."""
    day = F.col("copy_day")
    versions = history.where(_open()).join(
        F.broadcast(_days(history, days)),
        (F.col("valid_from") <= day) & (F.col("valid_to").isNull() | (F.col("valid_to") > day)))
    overdue = is_overdue(day)
    return versions.groupBy("copy_day", "danger_class").agg(
        F.count("*").alias("open"), _count(overdue).alias("overdue"),
        _count(overdue & F.col("owner_reported_on").isNotNull()).alias("overdue_owner_reported"))


def violation_changes(history: DataFrame, first_day: date) -> DataFrame:
    """What happened between copies. One violation can count under several kinds of change on the same day."""
    later = history.where(F.col("valid_from") > F.lit(first_day))
    old = history.where(F.col("ended_by") == "changed").select(
        F.col("violation_id"), F.col("valid_to").alias("valid_from"),
        *(F.col(c).alias(f"old_{c}") for c in ("status", "due_date", "owner_reported_on", "danger_class")),
        F.lit(True).alias("has_old"))
    returned = history.where(F.col("ended_by") == "not listed").select("violation_id").distinct().withColumn(
        "was_gone", F.lit(True))
    pairs = later.join(old, ["violation_id", "valid_from"], "left").join(returned, "violation_id", "left")
    has_old = F.col("has_old").isNotNull()
    kinds = F.array(
        F.when(~has_old & F.col("was_gone").isNull(), "new"),
        F.when(~has_old & F.col("was_gone").isNotNull(), "listed again"),
        F.when(has_old & (F.col("old_status") == "Open") & (F.col("status") == "Close"), "closed"),
        F.when(has_old & (F.col("old_status") == "Close") & (F.col("status") == "Open"), "reopened"),
        F.when(has_old & ~F.col("old_due_date").eqNullSafe(F.col("due_date")), "due date moved"),
        F.when(has_old & F.col("old_owner_reported_on").isNull() & F.col("owner_reported_on").isNotNull(),
               "owner reported a repair"),
        F.when(has_old & (F.col("old_danger_class") != F.col("danger_class")), "danger level changed"))
    happened = pairs.select(F.col("valid_from").alias("copy_day"), "danger_class", F.explode(kinds).alias("change")).where(
        F.col("change").isNotNull())
    gone = history.where(F.col("ended_by") == "not listed").select(
        F.col("valid_to").alias("copy_day"), "danger_class", F.lit("no longer listed").alias("change"))
    return happened.unionByName(gone).groupBy("copy_day", "danger_class", "change").agg(F.count("*").alias("violations"))


def last_settled_month(day: date) -> date:
    months = day.year * 12 + day.month - 1 - SETTLING_MONTHS
    return date(months // 12, months % 12 + 1, 1)


def monthly_cost(orders: DataFrame, buildings: DataFrame, day: date) -> DataFrame:
    """Completed contractor orders, by the month the order was created."""
    month = F.trunc("created_on", "month")
    return (orders.where("counts_as_cost").join(buildings.select("building_id", "community_board"), "building_id", "left")
            .groupBy(month.alias("month"), "work_type",
                     F.coalesce("community_board", F.lit(UNKNOWN)).alias("community_board"))
            .agg(F.count("*").alias("orders"), F.sum("amount").cast("decimal(14,2)").alias("cost"))
            .withColumn("is_demolition", F.col("work_type") == DEMOLITION)
            .withColumn("is_settled", F.col("month") <= F.lit(last_settled_month(day))))


def cost_changes(cost: DataFrame) -> DataFrame:
    """For each settled month: how much each kind of work added to or took from the total. The parts add up exactly."""
    settled = cost.where("is_settled").groupBy("month", "work_type").agg(F.sum("cost").alias("cost"))
    span = settled.agg(F.min("month").alias("a"), F.max("month").alias("b"))
    months = span.where("a IS NOT NULL").select(F.explode(F.expr("sequence(a, b, interval 1 month)")).alias("month"))
    grid = months.crossJoin(settled.select("work_type").distinct())
    zero = F.lit(0).cast("decimal(14,2)")
    full = grid.join(settled, ["month", "work_type"], "left").select(
        "month", "work_type", F.coalesce("cost", zero).cast("decimal(14,2)").alias("cost"))
    earlier = full.select(F.add_months("month", 1).alias("month"), "work_type", F.col("cost").alias("previous_cost"))
    return (full.join(earlier, ["month", "work_type"])
            .withColumn("change", (F.col("cost") - F.col("previous_cost")).cast("decimal(14,2)"))
            .where((F.col("cost") != 0) | (F.col("previous_cost") != 0))
            .withColumn("is_demolition", F.col("work_type") == DEMOLITION))
