"""Read and write tables without the transformations knowing where they live.

* Databricks: managed Delta tables in Unity Catalog (``saveAsTable``).
* Microsoft Fabric: managed Delta tables in the attached lakehouse, written the same way.
* Local: Parquet folders written through Apache Arrow. Spark's own Parquet
  writer needs Hadoop ``winutils.exe`` on Windows; Arrow does not, and Spark
  reads the result natively. Each write replaces the folder atomically
  (write to a temporary folder, then rename), so a failed write never leaves
  a half-written table.
"""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
from pyspark.sql import DataFrame, SparkSession

from property_platform.config import Settings


def ensure_namespace(spark: SparkSession, settings: Settings) -> None:
    """Create the schema, and on Databricks the volume for the downloaded copies, if they are missing."""
    if settings.env == "fabric":
        # The same rules as elsewhere, whatever the workspace's own settings are.
        spark.conf.set("spark.sql.ansi.enabled", "true")
        spark.conf.set("spark.sql.session.timeZone", "UTC")
        spark.sql(f"CREATE SCHEMA IF NOT EXISTS {settings.table_root}")
    if settings.env == "databricks":
        spark.sql(f"CREATE SCHEMA IF NOT EXISTS {settings.table_root}")
        spark.sql(f"CREATE VOLUME IF NOT EXISTS {settings.table_root}.raw")


def spark_path(path: Path | str) -> str:
    """Fabric shows the lakehouse to Python as a folder, but Spark wants the path inside the lakehouse ("Files/...")."""
    return Path(path).as_posix().removeprefix("/lakehouse/default/")


def published(df: DataFrame, settings: Settings, name: str) -> DataFrame:
    """The table just written. Where nothing is cached, reading it saves computing it again."""
    return df.sparkSession.table(settings.table_ref(name)) if settings.managed else df


def cache(df: DataFrame, settings: Settings) -> DataFrame:
    """Cache locally only. Databricks' serverless compute can't, and Fabric follows the same path as Databricks."""
    return df if settings.managed else df.cache()


def release(df: DataFrame, settings: Settings) -> None:
    if not settings.managed:
        df.unpersist()


def write_table(df: DataFrame, settings: Settings, name: str) -> int:
    """Replace table ``name`` with ``df``. Returns the number of rows written."""
    ref = settings.table_ref(name)
    if settings.managed:
        df.write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(ref)
        return df.sparkSession.table(ref).count()

    return _swap_in(df.toArrow(), Path(ref))


def _swap_in(arrow_table: pa.Table, target: Path) -> int:
    """Write a local table to a staging folder, then rename it into place."""
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(f".{target.name}.{uuid.uuid4().hex[:8]}.tmp")
    staging.mkdir()
    pq.write_table(arrow_table, staging / "part-00000.parquet")
    backup = target.with_name(f".{target.name}.old")
    if target.exists():
        if backup.exists():
            shutil.rmtree(backup)
        target.rename(backup)
    staging.rename(target)
    if backup.exists():
        shutil.rmtree(backup)
    return arrow_table.num_rows


def append_records(spark: SparkSession, settings: Settings, name: str, records: list[dict], ddl_schema: str) -> None:
    """Append a few plain-Python records (used for the run log).

    Locally the records go straight to Parquet through Arrow: no Spark job, so the
    run log still works when Spark itself is the thing that failed.
    """
    ref = settings.table_ref(name)
    if settings.managed:
        (spark.createDataFrame(records, ddl_schema)
         .write.mode("append").option("mergeSchema", "true").saveAsTable(ref))
        return
    names = [column.strip().split(" ")[0] for column in ddl_schema.split(",")]
    table = pa.table({column: pa.array([str(r[column]) if r[column] is not None else None for r in records],
                                       pa.string()) for column in names})
    target = Path(ref)
    target.mkdir(parents=True, exist_ok=True)
    pq.write_table(table, target / f"part-{uuid.uuid4().hex}.parquet")


def read_table(spark: SparkSession, settings: Settings, name: str) -> DataFrame:
    ref = settings.table_ref(name)
    if settings.managed:
        return spark.table(ref)
    # Pass the part files explicitly: listing a folder goes through Hadoop's native
    # Windows I/O (winutils/hadoop.dll), reading named files does not.
    files = sorted(str(path) for path in Path(ref).glob("*.parquet"))
    if not files:
        raise FileNotFoundError(f"table {name!r} has no data at {ref}")
    return spark.read.parquet(*files)


def table_exists(spark: SparkSession, settings: Settings, name: str) -> bool:
    ref = settings.table_ref(name)
    if settings.managed:
        return spark.catalog.tableExists(ref)
    return Path(ref).exists()
