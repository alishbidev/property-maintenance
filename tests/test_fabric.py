"""The Fabric version against real Delta tables, with the versions of Fabric's Runtime 2.0. Runs on GitHub, not on Windows.

It can't show how Fabric itself behaves: sign-in, the lakehouse and scheduling still need a real workspace.
"""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from small_copy import save_copy, weather_text
from test_weather import DAY, every_day, heat

delta = pytest.importorskip("delta", reason="needs the delta-spark package, installed only for this test on GitHub")

from pyspark.sql import SparkSession  # noqa: E402

from property_platform import config, pipeline, storage, weather  # noqa: E402
from property_platform.__main__ import totals  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FIRST = "2025-01-31"


@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    os.environ["PYSPARK_PYTHON"] = sys.executable
    builder = (SparkSession.builder.master("local[2]").appName("fabric-tests")
               .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
               .config("spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog")
               .config("spark.sql.sources.default", "delta").config("spark.sql.shuffle.partitions", "2")
               .config("spark.databricks.delta.snapshotPartitions", "2").config("spark.ui.enabled", "false")
               .config("spark.sql.warehouse.dir", str(tmp_path_factory.mktemp("lakehouse"))))
    session = delta.configure_spark_with_delta_pip(builder).getOrCreate()
    yield session
    session.stop()


def fill(base):
    save_copy(base, FIRST, violations={"900": {}, "901": {}}, problems={"1": heat("1", "2024-01-05")})
    save_copy(base, DAY, violations={"900": {"violationstatus": "Close"}, "902": {}},
              problems={"1": heat("1", "2024-01-05"), "2": heat("2", "2025-01-10")})


def test_same_tables_as_on_a_computer(spark, tmp_path):
    fabric = config.fabric_settings("property", str(tmp_path / "f"))
    fill(tmp_path / "f" / "copies_base")
    (tmp_path / "f" / "raw").mkdir()
    shutil.move(tmp_path / "f" / "copies_base" / "raw", tmp_path / "f" / "raw" / "copies")
    local = config.local_settings(tmp_path / "l")
    fill(tmp_path / "l")
    storage.ensure_namespace(spark, fabric)
    found = []
    for settings in (fabric, local):
        assert [r.copy_day for r in pipeline.catch_up(spark, settings)] == [FIRST, DAY]
        weather.snapshot(DAY, settings.weather_dir, lambda _: weather_text(every_day()))
        weather.load(spark, settings, DAY)
        found.append(totals(spark, settings))
        pipeline.catch_up(spark, settings)  # the same copy again
        weather.load(spark, settings, DAY)
        assert totals(spark, settings) == found[-1]
    assert found[0] == found[1] and found[0].count("\n") == 16
    kind = spark.sql(f"DESCRIBE DETAIL property.{config.VIOLATION_HISTORY}").first()
    assert kind.format == "delta"


def test_the_notebook_runs_from_the_wheel_and_a_failure_is_not_hidden(spark, tmp_path, monkeypatch, request):
    lakehouse = Path("/lakehouse/default")
    if not os.access(lakehouse if lakehouse.exists() else "/", os.W_OK):
        pytest.skip("needs a writable /lakehouse/default")
    files = lakehouse / "Files"
    shutil.rmtree(files, ignore_errors=True)
    (files / "wheels").mkdir(parents=True)
    shutil.copy(next((ROOT / "dist").glob("*.whl")), files / "wheels")
    fill(tmp_path)
    shutil.copytree(tmp_path / "raw", files / "raw" / "copies")
    # Spark is given "Files/...", which Fabric looks up in the attached lakehouse. Here Spark looks in the folder it started in.
    link = Path(spark._jvm.java.lang.System.getProperty("user.dir"), "Files")
    link.symlink_to(files)
    request.addfinalizer(link.unlink)
    cells = ["".join(c["source"]) for c in json.loads((ROOT / "fabric" / "property_daily.ipynb").read_text("utf-8"))["cells"]
             if c["cell_type"] == "code"]
    monkeypatch.setattr(sys, "path", list(sys.path))
    weather.snapshot(DAY, files / "raw" / "weather", lambda _: weather_text(every_day()))
    spark.sql("DROP SCHEMA IF EXISTS property CASCADE")
    for name in [n for n in sys.modules if n.split(".")[0] == "property_platform"]:
        monkeypatch.delitem(sys.modules, name)  # so that the notebook has to import the package it unpacked
    place = {}
    exec(cells[0], place)
    unpacked = {name: sys.modules[f"property_platform.{name}"] for name in ("download", "weather")}
    assert Path(unpacked["weather"].__file__).is_relative_to(place["folder"])
    monkeypatch.setattr(unpacked["download"], "today", lambda: DAY)
    for cell in cells[1:]:
        exec(cell, place)
    assert spark.table("property.gold_heat_by_month").count() == 9  # January to May, October to December, January
    monkeypatch.setattr(unpacked["download"], "today", lambda: "2025-02-02")
    monkeypatch.setattr(unpacked["weather"], "snapshot", lambda *_: (_ for _ in ()).throw(OSError("no connection")))
    with pytest.raises(RuntimeError, match="weather failed: no connection"):
        exec(cells[3], place)
