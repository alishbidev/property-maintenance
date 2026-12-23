"""The city's text files to typed tables. Nothing is dropped: every row of the copy is a row here.

The downloaded copy itself is the raw layer. It is never changed, and its fingerprints are checked before each load.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pyarrow as pa
from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

from property_platform import storage
from property_platform.sources import SOURCES

# Our wording for the city's codes; the city's guide doesn't explain them. A code not listed is shown as it is.
WORK_TYPES = {"GC": "General repairs", "DELEAD": "Lead paint removal", "PLUMB": "Plumbing", "UTIL": "Utility bills",
              "ELEV": "Elevators", "HEAT": "Heating", "ELEC": "Electrical work", "EXTERM": "Pest control",
              "ASBEST": "Asbestos removal", "DEMOL": "Demolition", "MISC": "Other"}
DEMOLITION = WORK_TYPES["DEMOL"]


def read_source(spark: SparkSession, folder: Path | str, name: str) -> DataFrame:
    """Every column as text. The files are named one by one, because listing a folder needs extra tools on Windows."""
    files = sorted(Path(folder, name).glob("part-*.csv.gz"))
    schema = ", ".join(f"`{column}` string" for column in SOURCES[name].columns)
    return spark.read.csv([storage.spark_path(f) for f in files], header=True, schema=schema, enforceSchema=False, escape='"',
                          mode="FAILFAST")


def _date(column: str) -> Column:
    return F.expr(f"try_cast(`{column}` AS date)")


def _time(column: str) -> Column:
    return F.expr(f"try_cast(`{column}` AS timestamp)")


def _money(column: str) -> Column:
    return F.expr(f"try_cast(`{column}` AS decimal(12,2))")


def _number(column: str) -> Column:
    return F.expr(f"try_cast(`{column}` AS int)")


def _categories(spark: SparkSession) -> DataFrame:
    with open(Path(__file__).with_name("order_categories.csv"), encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))
    return spark.createDataFrame(pa.table({"_number": [r["order_number"].lstrip("0") for r in rows],
                                           "category": [r["category"] for r in rows]}))


def violations(recent: DataFrame, older: DataFrame) -> DataFrame:
    """`due_date` is the postponed date where the city granted one, else the original date."""
    both = recent.withColumn("in_older_list", F.lit(False)).unionByName(older.withColumn("in_older_list", F.lit(True)))
    typed = both.select(
        F.col("violationid").alias("violation_id"), F.col("buildingid").alias("building_id"),
        F.col("class").alias("danger_class"), F.trim("ordernumber").alias("order_number"),
        _date("inspectiondate").alias("inspected_on"),
        _date("originalcorrectbydate").alias("original_due_date"), _date("newcorrectbydate").alias("postponed_due_date"),
        F.coalesce(_date("newcorrectbydate"), _date("originalcorrectbydate")).alias("due_date"),
        _date("certifieddate").alias("owner_reported_on"),
        F.col("violationstatus").alias("status"), F.col("currentstatus").alias("status_detail"),
        _date("currentstatusdate").alias("status_date"), (F.col("rentimpairing") == "Y").alias("is_rent_impairing"),
        "in_older_list")
    number = F.regexp_replace("order_number", "^0+", "")
    return (typed.withColumn("_number", number).join(F.broadcast(_categories(typed.sparkSession)), "_number", "left")
            .drop("_number"))


def problems(raw: DataFrame) -> DataFrame:
    return raw.select(
        "problem_id", "complaint_id", "building_id", _time("received_date").alias("received_at"),
        F.col("unit_type").alias("location"), F.col("type").alias("urgency"), F.col("major_category").alias("category"),
        F.col("minor_category").alias("subcategory"), F.col("problem_code").alias("problem"),
        F.col("problem_status").alias("status"), _time("problem_status_date").alias("status_at"),
        (F.col("problem_duplicate_flag") == "Y").alias("is_duplicate"))


def _work_type() -> Column:
    pairs = [F.lit(x) for pair in WORK_TYPES.items() for x in pair]
    code = F.col("worktypegeneral")
    return F.coalesce(F.element_at(F.create_map(*pairs), code), code)


def repair_orders(contractor: DataFrame, handyman: DataFrame) -> DataFrame:
    """Both kinds of order. `counts_as_cost` holds the cost rule, so that no other place has to repeat it."""
    def shared(kind: str, letter: str) -> list[Column]:
        return [F.concat(F.lit(f"{kind}-"), F.col(f"{letter}id")).alias("order_id"), F.lit(kind).alias("order_type"),
                F.col("buildingid").alias("building_id"), _work_type().alias("work_type"),
                F.col(f"{letter}statusreason").alias("status_reason"), _date(f"{letter}createdate").alias("created_on")]
    both = contractor.select(
        *shared("contractor", "omo"), _date("omoawarddate").alias("awarded_on"),
        (_money("omoawardamount") + F.coalesce(_money("netchangeorders"), F.lit(0))).cast("decimal(12,2)").alias("amount"),
    ).unionByName(handyman.select(
        *shared("handyman", "hwo"), F.lit(None).cast("date").alias("awarded_on"), _money("chargeamount").alias("amount")))
    done = F.coalesce(F.col("status_reason") == "OMO Completed", F.lit(False))
    # $1 is the city's placeholder, mostly for utility bills. Handyman orders carry fees, not the price of the work.
    return (both.withColumn("is_completed", done)
            .withColumn("counts_as_cost", done & (F.col("order_type") == "contractor") & (F.col("amount") != 1)))


def buildings(raw: DataFrame) -> DataFrame:
    return raw.select(
        F.col("buildingid").alias("building_id"), F.concat_ws(" ", "housenumber", "streetname").alias("address"), "zip",
        F.col("communityboard").alias("community_board"), F.col("managementprogram").alias("management_program"),
        F.col("dobbuildingclass").alias("building_class"), _number("legalstories").alias("stories"),
        (F.coalesce(_number("legalclassa"), F.lit(0)) + F.coalesce(_number("legalclassb"), F.lit(0))).alias("homes"),
        "lifecycle", F.col("recordstatus").alias("record_status"))
