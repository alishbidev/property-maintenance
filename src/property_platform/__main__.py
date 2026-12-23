"""Command line: python -m property_platform <command>

download  save today's copy of the city data, or go on with an unfinished one
load      load every downloaded copy that isn't loaded yet (--day: only that one), then print the main results
weather   download the newest weather and load it next to the heating problems (after load)
rebuild   start the tables over from all downloaded copies
show      print the main results
totals    print a row count and a fingerprint per table, to compare two places
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pyspark.sql import SparkSession
from pyspark.sql import functions as F

from property_platform import config, download, pipeline, storage, weather
from property_platform.config import Settings, databricks_settings, fabric_settings, local_settings
from property_platform.spark import get_spark

LEVELS = {"C": "C, immediately hazardous", "B": "B, hazardous", "A": "A, not hazardous", "I": "I, information only"}

RESULTS = (config.OVERDUE_BY_BUILDING, config.OVERDUE_BY_CATEGORY, config.OVERDUE_BY_COPY, config.VIOLATION_CHANGES,
           config.MONTHLY_COST, config.COST_CHANGES)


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
    if storage.table_exists(spark, settings, config.HEAT_BY_MONTH):
        out.append(weather.show(spark, settings))
    return "\n".join(out)


def totals(spark: SparkSession, settings: Settings) -> str:
    """Equal lines mean equal tables, whatever the order of the rows."""
    out = []
    weather_tables = [name for name in (config.WEATHER, config.HEAT_BY_DAY, config.HEAT_BY_MONTH)
                      if storage.table_exists(spark, settings, name)]
    for name in (*pipeline.SILVER.values(), *pipeline.HISTORY.values(), *RESULTS, config.COPIES, *weather_tables):
        table = storage.read_table(spark, settings, name)
        text = F.concat_ws("|", *(F.coalesce(F.col(c).cast("string"), F.lit("(empty)")) for c in sorted(table.columns)))
        found = table.agg(F.count("*").alias("n"), F.sum(F.xxhash64(text).cast("decimal(38,0)")).alias("h")).first()
        out.append(f"{name:<26}{found.n:>10} {found.h}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="property-pipeline", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["download", "load", "weather", "rebuild", "show", "totals"])
    parser.add_argument("--day", help="YYYY-MM-DD")
    parser.add_argument("--env", choices=["local", "databricks", "fabric"], default="local")
    parser.add_argument("--catalog", default="workspace")
    parser.add_argument("--schema", default="property")
    options = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stdout)
    logging.getLogger("py4j").setLevel(logging.WARNING)
    settings = {"local": local_settings, "databricks": lambda: databricks_settings(options.catalog, options.schema),
                "fabric": lambda: fabric_settings(options.schema)}[options.env]()
    try:
        if settings.managed:
            storage.ensure_namespace(get_spark(), settings)
        if options.what == "download":
            root, day = Path(settings.raw_dir), options.day or download.today()
            if day in download.finished(root):
                print(f"The copy of {day} is already complete.")
            else:
                download.snapshot(day, root)
            return 0
        if options.what == "load" and options.day:
            pipeline.load(get_spark(), settings, options.day)
        elif options.what == "weather":
            day = options.day or download.today()
            print(f"weather: {weather.snapshot(day, settings.weather_dir):,} rows saved on {day}", flush=True)
            weather.load(get_spark(), settings, day)
        elif options.what in ("load", "rebuild"):
            pipeline.catch_up(get_spark(), settings, rebuild=options.what == "rebuild")
    except Exception as error:  # noqa: BLE001
        # Raise, not return: a Databricks job ignores what the command returns.
        raise SystemExit(f"{options.what} failed: {str(error).split('JVM stacktrace:')[0][:1000]}") from None
    print(totals(get_spark(), settings) if options.what == "totals" else show(get_spark(), settings))
    return 0


if __name__ == "__main__":
    main()
