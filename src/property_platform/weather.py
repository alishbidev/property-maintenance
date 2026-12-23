"""A second publisher: daily weather from NOAA, the US weather service, next to the city's heating problems.

    python -m property_platform weather     # download, check and load; run it after `load`

Kept apart from the city's copies on purpose. If NOAA is down or changes something, the overdue and cost tables are
already loaded and stay as they are. NOAA publishes about two weeks late, so these results end earlier than the others.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

from property_platform import config, download, pipeline, quality, storage
from property_platform.config import Settings
from property_platform.quality import CheckResult
from property_platform.sources import SINCE

LOGGER = logging.getLogger(__name__)
SITE = "https://www.ncei.noaa.gov/access/services/data/v1"
MAIN, SECOND = "USW00094728", "USW00014732"  # Central Park gives the figures; LaGuardia only checks them
VALUES = ("TMIN", "TMAX", "PRCP")
COLUMNS = ("STATION", "DATE", *(c for v in sorted(VALUES) for c in (v, f"{v}_ATTRIBUTES")))
HEATING = "HEAT/HOT WATER"
SEASON_MONTHS = (10, 11, 12, 1, 2, 3, 4, 5)  # the city's heating season: 1 October to 31 May
BAND, COLDEST, WARMEST = 5, -10, 20  # degrees Celsius; the outer bands take everything beyond them
LATE_DAYS, STATIONS_APART = 45, 3


def fetch(before: str) -> str:
    """All days from SINCE up to, but not including, `before`."""
    last = (date.fromisoformat(before) - timedelta(days=1)).isoformat()
    return download.fetch_url(f"{SITE}?" + urlencode({
        "dataset": "daily-summaries", "stations": f"{MAIN},{SECOND}", "startDate": SINCE, "endDate": last,
        "dataTypes": ",".join(VALUES), "units": "metric", "format": "csv", "includeAttributes": "true"}))


def snapshot(day: str, root: Path, get: Callable[[str], str] = fetch) -> int:
    """Save the weather as it is known on `day`. A finished file is never changed. Returns the number of rows."""
    folder = root / download.as_date(day).isoformat()
    if (folder / "manifest.json").exists():
        return json.loads((folder / "manifest.json").read_text(encoding="utf-8"))["rows"]
    text = get(day)
    found = download.read_rows(text)
    if not found or tuple(found[0]) != COLUMNS:  # NOAA also answers a request it doesn't understand with "200 OK"
        raise ValueError(f"weather: NOAA's columns are not the expected ones: {found[0][:8] if found else 'no answer'}")
    rows, earlier = len(found) - 1, download.finished(root)
    before = json.loads((root / earlier[-1] / "manifest.json").read_text(encoding="utf-8"))["rows"] if earlier else 1
    if rows < before:  # days are only ever added, and NOAA gives no row count to compare with
        raise ValueError(f"weather: NOAA sent {rows} rows, fewer than the {before} expected. The file was not kept.")
    folder.mkdir(parents=True, exist_ok=True)
    body = gzip.compress(text.encode("utf-8"), mtime=0)
    (folder / "weather.csv.gz").write_bytes(body)
    (folder / "manifest.json").write_text(json.dumps({
        "day": day, "finished_at": datetime.now(UTC).isoformat(timespec="seconds"), "site": SITE, "rows": rows,
        "sha256": hashlib.sha256(body).hexdigest()}, indent=1) + "\n", encoding="utf-8")
    return rows


def read(spark: SparkSession, root: Path, day: str) -> DataFrame:
    path = root / day / "weather.csv.gz"
    expected = json.loads((root / day / "manifest.json").read_text(encoding="utf-8"))["sha256"]
    body = path.read_bytes()
    if hashlib.sha256(body).hexdigest() != expected:
        raise ValueError(f"The weather file of {day} is damaged.")
    header = next(csv.reader(io.StringIO(gzip.decompress(body).decode("utf-8"))))
    return spark.read.csv(storage.spark_path(path), header=True, schema=", ".join(f"`{c}` string" for c in header),
                          enforceSchema=False, escape='"', mode="FAILFAST")


def clean(raw: DataFrame) -> DataFrame:
    """One row per station and day. A value that failed NOAA's own check becomes empty and is counted."""
    def failed(name: str) -> Column:  # attributes are "measurement,quality,source,time"; a filled quality flag means failed
        return F.coalesce(F.trim(F.split(F.col(f"{name}_ATTRIBUTES"), ",")[1]) != "", F.lit(False))

    def value(name: str) -> Column:
        return F.when(~failed(name), F.expr(f"try_cast(trim({name}) AS decimal(5,1))"))
    return raw.select(
        F.col("STATION").alias("station"), F.expr("try_cast(DATE AS date)").alias("day"),
        value("TMIN").alias("min_temp"), value("TMAX").alias("max_temp"), value("PRCP").alias("rain_mm"),
        sum((failed(v).cast("int") for v in VALUES), F.lit(0)).alias("values_refused"))


def _in_season() -> Column:
    return F.month("day").isin(*SEASON_MONTHS)


def heat_by_day(weather: DataFrame, problems: DataFrame, day: date) -> DataFrame:
    """One row per day with weather: how cold it was, and how many buildings reported a heating problem.

    Buildings are counted, not reports. The city marks repeated reports as duplicates only later, so a count of reports
    without duplicates always looks too high in the newest months.
    """
    reports = problems.where(F.col("category") == HEATING).groupBy(F.to_date("received_at").alias("day")).agg(
        F.countDistinct("building_id").alias("buildings_reporting"), F.count("*").alias("reports"))
    middle = ((F.col("min_temp") + F.col("max_temp")) / 2).cast("decimal(5,2)")
    band = F.least(F.greatest(F.floor(middle / BAND) * BAND, F.lit(COLDEST)), F.lit(WARMEST)).cast("int")
    days = (weather.where((F.col("station") == MAIN) & middle.isNotNull() & (F.col("day") < F.lit(day)))
            .select("day", "min_temp", "max_temp", middle.alias("mean_temp"), band.alias("temp_band"), "rain_mm")
            .join(reports, "day", "left").fillna(0, ["buildings_reporting", "reports"])
            .withColumn("in_season", _in_season()))
    usual = days.where("in_season").groupBy("temp_band").agg(
        F.round(F.sum("buildings_reporting").cast("decimal(18,4)") / F.count("*"), 2).cast("decimal(10,2)").alias("usual"))
    return (days.join(F.broadcast(usual), "temp_band", "left")
            .withColumn("usual_at_this_temp", F.when(F.col("in_season"), F.col("usual"))).drop("usual"))


def heat_by_month(by_day: DataFrame) -> DataFrame:
    """Heating-season months next to the same month a year earlier. The two parts add up exactly to the change.

    `change_from_weather` is what the difference in temperature would usually bring; `change_other` is all the rest.
    """
    month = F.trunc("day", "month")
    months = by_day.where("in_season").groupBy(month.alias("month")).agg(
        F.count("*").alias("days"), F.avg("mean_temp").cast("decimal(5,2)").alias("mean_temp"),
        F.sum("buildings_reporting").alias("building_days"),
        F.sum("usual_at_this_temp").cast("decimal(14,2)").alias("usual_at_this_temp"))
    months = months.withColumn("is_complete", F.col("days") == F.dayofmonth(F.last_day("month")))
    earlier = months.where("is_complete").select(
        F.add_months("month", 12).alias("month"), F.col("building_days").alias("year_before"),
        F.col("mean_temp").alias("mean_temp_year_before"), F.col("usual_at_this_temp").alias("_usual_before"))
    comparable = F.col("is_complete") & F.col("year_before").isNotNull()
    change = F.col("building_days") - F.col("year_before")
    usual_change = (F.col("usual_at_this_temp") - F.col("_usual_before")).cast("decimal(14,2)")
    return (months.join(earlier, "month", "left")
            .withColumn("change", F.when(comparable, change))
            .withColumn("change_from_weather", F.when(comparable, usual_change))
            .withColumn("change_other", F.when(comparable, (change - usual_change).cast("decimal(14,2)")))
            .drop("_usual_before"))


def weather_checks(raw: DataFrame, weather: DataFrame, day: date) -> list[CheckResult]:
    unreadable = sum((F.col(v).isNotNull() & F.expr(f"try_cast(trim({v}) AS decimal(5,1))").isNull()).cast("int")
                     for v in VALUES)
    bad = raw.agg(F.sum(unreadable)).first()[0] or 0
    main = F.col("station") == MAIN
    found = weather.agg(
        F.count("*").alias("n"), F.countDistinct("station", "day").alias("keys"),
        F.sum((~F.col("station").isin(MAIN, SECOND)).cast("int")).alias("strangers"),
        F.sum(F.coalesce((F.col("min_temp") > F.col("max_temp")) | (F.col("min_temp") < -40) | (F.col("max_temp") > 50),
                         F.lit(False)).cast("int")).alias("impossible"),
        F.sum("values_refused").alias("refused"), F.min(F.when(main, F.col("day"))).alias("a"),
        F.max(F.when(main, F.col("day"))).alias("b"),
        F.count(F.when(main & F.col("min_temp").isNotNull() & F.col("max_temp").isNotNull(), 1)).alias("usable")).first()
    middle = (F.col("min_temp") + F.col("max_temp")) / 2
    pairs = weather.groupBy("day").pivot("station", [MAIN, SECOND]).agg(F.first(middle))
    apart = pairs.agg(F.avg(F.abs(F.col(MAIN) - F.col(SECOND))).cast("double")).first()[0]
    span = (found.b - found.a).days + 1 if found.b else 0

    def warn(name: str, good: bool, observed, expected: str) -> CheckResult:
        return CheckResult(f"weather_{name}", good, "warn", str(observed), expected)
    return [quality._equal("weather_station_and_day_unique", found["keys"], found.n),
            quality._equal("weather_starts_on_the_first_day", str(found.a), SINCE),
            quality._equal("weather_unreadable_values", bad, 0),
            quality._equal("weather_impossible_temperatures", found.impossible or 0, 0),
            quality._equal("weather_unknown_station", found.strangers or 0, 0),
            warn("days_missing", found.usable == span, span - found.usable, "0"),
            warn("values_refused_by_noaa", not found.refused, found.refused, "0"),
            warn("is_recent", bool(found.b) and (day - found.b).days <= LATE_DAYS, found.b, f"at most {LATE_DAYS} days old"),
            warn("stations_agree", apart is not None and apart < STATIONS_APART,
                 None if apart is None else round(apart, 2), f"< {STATIONS_APART} degrees apart on average")]


def heat_checks(problems: DataFrame, by_day: DataFrame, by_month: DataFrame) -> list[CheckResult]:
    pairs = problems.where(F.col("category") == HEATING).select(F.to_date("received_at").alias("day"), "building_id").distinct()
    expected = pairs.join(by_day.select("day"), "day", "left_semi").count()
    days = by_day.agg(F.sum("buildings_reporting").alias("n"),
                      F.sum(F.when(F.col("in_season"), F.col("buildings_reporting"))).alias("season")).first()
    months = by_month.agg(F.sum("building_days").alias("n"), F.sum(
        (F.col("change") != F.col("change_from_weather") + F.col("change_other")).cast("int")).alias("wrong")).first()
    return [quality._equal("heat_by_day_equals_problems", days.n or 0, expected),
            quality._equal("heat_by_month_equals_days", months.n or 0, days.season or 0),
            quality._equal("heat_changes_add_up", months.wrong or 0, 0)]


def load(spark: SparkSession, settings: Settings, day: str) -> pipeline.RunReport:
    """Load the weather saved on `day`, with the heating problems of the newest city copy."""
    report = pipeline.new_report(day)
    try:
        loaded = pipeline.loaded_days(spark, settings)
        if not loaded:
            raise FileNotFoundError("No copy of the city's data is loaded yet. Run the load step first.")

        def gate(found: list[CheckResult]) -> None:
            pipeline.log_checks(report, found)
            quality.enforce(found)
        problems = storage.read_table(spark, settings, config.PROBLEMS)
        raw = read(spark, settings.weather_dir, day)
        weather = storage.cache(clean(raw), settings)
        gate(weather_checks(raw, weather, download.as_date(day)))
        by_day = storage.cache(heat_by_day(weather, problems, loaded[-1]), settings)
        by_month = storage.cache(heat_by_month(by_day), settings)
        gate(heat_checks(problems, by_day, by_month))
        for name, table in ((config.WEATHER, weather), (config.HEAT_BY_DAY, by_day), (config.HEAT_BY_MONTH, by_month)):
            report.row_counts[name] = storage.write_table(table, settings, name)
        for table in (weather, by_day, by_month):
            storage.release(table, settings)
        report.status = "succeeded"
    except Exception as error:
        pipeline.log_failure(report, "weather", error)
        raise
    finally:
        pipeline.record(spark, settings, report)
    return report


def show(spark: SparkSession, settings: Settings) -> str:
    months = [r for r in storage.read_table(spark, settings, config.HEAT_BY_MONTH).orderBy("month").collect()
              if r.change is not None][-8:]
    last = storage.read_table(spark, settings, config.HEAT_BY_DAY).agg(F.max("day")).first()[0]
    out = [f"\nHeating problems and the weather, up to {last}",
           "  A building counts once for each day it reported. Compared with the same month a year before.",
           f"  {'Month':<16}{'Buildings':>10}{'Change':>9}{'Weather':>9}{'Other':>8}   Average temperature"]
    out += [f"  {r.month:%B %Y}".ljust(18) + f"{r.building_days:>10,}{r.change:>+9,}{r.change_from_weather:>+9,.0f}"
            f"{r.change_other:>+8,.0f}   {r.mean_temp:.1f} C, was {r.mean_temp_year_before:.1f} C" for r in months]
    return "\n".join(out)
