"""Keep every version of a record, because the city overwrites the old one.

Each row is one version: it was true from the copy of `valid_from` up to, but not including, the copy of `valid_to`.
The current version has no `valid_to`. `ended_by` says why a version ended: "changed", or "not listed" when the record
is missing from the newer copy.
"""

from __future__ import annotations

from datetime import date

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

TRACKED = {  # table key and the columns whose changes are kept
    "violations": ("violation_id", ("danger_class", "status", "status_detail", "status_date", "due_date",
                                    "owner_reported_on")),
    "problems": ("problem_id", ("status", "status_at", "is_duplicate")),
    "orders": ("order_id", ("status_reason", "amount", "counts_as_cost")),
}


def rewind(history: DataFrame, day: date) -> DataFrame:
    """The history as it was before the copy of `day`, so that loading a copy twice gives the same result."""
    ended_today = F.col("valid_to") == F.lit(day)
    return (history.where(F.col("valid_from") < F.lit(day))
            .withColumn("ended_by", F.when(ended_today, None).otherwise(F.col("ended_by")))
            .withColumn("valid_to", F.when(ended_today, None).otherwise(F.col("valid_to"))))


def apply_copy(history: DataFrame | None, current: DataFrame, kind: str, day: date) -> DataFrame:
    """Add the copy of `day` to the history. `current` holds all records of that copy."""
    key, tracked = TRACKED[kind]
    current = current.select(key, *tracked)
    first = current.select("*", F.lit(day).alias("valid_from"), F.lit(None).cast("date").alias("valid_to"),
                           F.lit(None).cast("string").alias("ended_by"))
    if history is None:
        return first
    before = rewind(history, day)
    ended = before.where(F.col("valid_to").isNotNull())
    running = before.where(F.col("valid_to").isNull())

    same = F.lit(True)
    for column in tracked:
        same = same & F.col(f"r.{column}").eqNullSafe(F.col(f"c.{column}"))
    seen = F.col(f"c.{key}").isNotNull()
    kept = running.alias("r").join(current.alias("c"), F.col(f"r.{key}") == F.col(f"c.{key}"), "left").select(
        *(F.col(f"r.{c}").alias(c) for c in (key, *tracked, "valid_from")),
        F.when(~(seen & same), F.lit(day)).alias("valid_to"),
        F.when(~seen, "not listed").when(~same, "changed").alias("ended_by"))
    added = first.alias("c").join(running.alias("r"), F.col(f"r.{key}") == F.col(f"c.{key}"), "left").where(
        F.col(f"r.{key}").isNull() | ~same).select("c.*")
    return ended.unionByName(kept).unionByName(added)


def as_of(history: DataFrame, day: date) -> DataFrame:
    """The records as they stood in the copy of `day`."""
    return history.where((F.col("valid_from") <= F.lit(day))
                         & (F.col("valid_to").isNull() | (F.col("valid_to") > F.lit(day))))
