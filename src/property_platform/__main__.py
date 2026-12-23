"""python -m property_platform load [--day YYYY-MM-DD]   load a downloaded copy into the tables (default: the newest)
python -m property_platform show                      print the main results
"""

from __future__ import annotations

import argparse
import logging
import sys

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from property_platform import config, download, pipeline, storage
from property_platform.config import Settings, local_settings
from property_platform.spark import get_spark

LEVELS = {"C": "C, immediately hazardous", "B": "B, hazardous", "A": "A, not hazardous", "I": "I, information only"}


def show(spark: SparkSession, settings: Settings) -> str:
    def table(name: str):
        return storage.read_table(spark, settings, name)
    out = []
    building = table(config.OVERDUE_BY_BUILDING)
    levels = {r.danger_class: r for r in building.groupBy("danger_class").agg(
        F.sum("overdue").alias("overdue"), F.sum("overdue_owner_reported").alias("reported"),
        F.sum("due_soon").alias("soon")).collect()}
    late = building.where("overdue > 0").select("building_id").distinct().count()
    out.append(f"Overdue on {building.select('copy_day').first()[0]}: {sum(r.overdue for r in levels.values()):,} "
               f"violations in {late:,} buildings")
    out += [f"  {LEVELS[c]:<26}{levels[c].overdue:>9,}   owner reported a repair {levels[c].reported:>7,}"
            f"   due in {config.DUE_SOON_DAYS} days {levels[c].soon:>7,}" for c in LEVELS if c in levels]
    out.append("\nMost overdue immediately hazardous violations")
    out += [f"  {r.address or 'building ' + r.building_id:<34}{r.overdue:>5,}   oldest due {r.oldest_due_date}" for r in
            building.where("danger_class = 'C'").orderBy(F.desc("overdue"), "building_id").limit(5).collect()]
    changes = table(config.COST_CHANGES)
    month = changes.agg(F.max("month")).first()[0]
    if month:
        parts = changes.where(F.col("month") == F.lit(month)).orderBy(F.desc(F.abs("change")), "work_type").collect()
        new, old = sum(p.cost for p in parts), sum(p.previous_cost for p in parts)
        out.append(f"\nCost of completed orders created in {month:%B %Y}: ${new:,.0f}, was ${old:,.0f} the month before")
        out += [f"  {p.work_type:<26}{p.change:>+12,.0f}" for p in parts if p.change]
    happened = table(config.VIOLATION_CHANGES)
    last = happened.agg(F.max("copy_day")).first()[0]
    if last:
        out.append(f"\nChanges found in the copy of {last}")
        out += [f"  {r.change:<26}{r.n:>9,}" for r in happened.where(F.col("copy_day") == F.lit(last)).groupBy("change")
                .agg(F.sum("violations").alias("n")).orderBy(F.desc("n")).collect()]
    else:
        out.append("\nNo changes to show yet: that needs a second copy.")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m property_platform", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["load", "show"])
    parser.add_argument("--day", help="the copy to load, YYYY-MM-DD")
    options = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("py4j").setLevel(logging.WARNING)
    settings = local_settings()
    if options.what == "load":
        try:
            pipeline.load(get_spark(), settings, options.day or download.latest())
        except Exception as error:  # noqa: BLE001 - the pipeline has already logged and recorded it
            raise SystemExit(f"The load failed: {str(error)[:1000]}") from None
    print(show(get_spark(), settings))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
