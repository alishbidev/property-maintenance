import csv
import gzip
import hashlib
import json
import os

import pytest

os.environ.setdefault("SPARK_MASTER", "local[2]")
os.environ.setdefault("SPARK_SHUFFLE_PARTITIONS", "2")
os.environ.setdefault("SPARK_DRIVER_MEMORY", "2g")

from property_platform.config import local_settings  # noqa: E402
from property_platform.sources import SOURCES  # noqa: E402

FILLED = {
    "violations": {"buildingid": "1", "class": "C", "inspectiondate": "2025-12-01T00:00:00.000", "ordernumber": "508",
                   "originalcorrectbydate": "2026-01-05T00:00:00.000", "currentstatus": "NOV SENT OUT",
                   "currentstatusdate": "2025-12-03T00:00:00.000", "violationstatus": "Open", "rentimpairing": "N"},
    "problems": {"complaint_id": "1", "building_id": "1", "received_date": "2025-12-01T10:00:00.000", "type": "EMERGENCY",
                 "major_category": "PLUMBING", "problem_status": "OPEN", "problem_status_date": "2025-12-01T11:00:00.000",
                 "problem_duplicate_flag": "N"},
    "contractor_orders": {"buildingid": "1", "worktypegeneral": "GC", "omostatusreason": "OMO Completed",
                          "omoawardamount": "100", "netchangeorders": "0", "omocreatedate": "2025-05-02T00:00:00.000"},
    "handyman_orders": {"buildingid": "1", "worktypegeneral": "GC", "hwostatusreason": "OMO Completed",
                        "hwocreatedate": "2025-05-02T00:00:00.000", "chargeamount": "12.5"},
    "buildings": {"housenumber": "10", "streetname": "MAIN, \"UPPER\" STREET", "zip": "10451", "communityboard": "1",
                  "legalclassa": "6", "lifecycle": "Building", "recordstatus": "Active"},
}
FILLED["older_open_violations"] = {**FILLED["violations"], "inspectiondate": "2010-01-01T00:00:00.000",
                                   "originalcorrectbydate": "2010-02-01T00:00:00.000"}


@pytest.fixture(scope="session")
def spark():
    from property_platform.spark import get_spark
    session = get_spark("property-platform-tests")
    yield session
    session.stop()


@pytest.fixture
def settings(tmp_path):
    return local_settings(tmp_path)


@pytest.fixture
def save_copy(tmp_path):
    """Writes a small downloaded copy: per source, {number: {column: value}}. Columns left out get an ordinary value."""
    def save(day, **rows):
        sources = {}
        for name, source in SOURCES.items():
            folder = tmp_path / "raw" / day / name
            folder.mkdir(parents=True)
            found = rows.get(name, {{"buildings": "1", "older_open_violations": "800"}.get(name, "900"): {}})
            part = folder / "part-0001.csv.gz"
            with gzip.open(part, "wt", encoding="utf-8", newline="") as file:
                writer = csv.writer(file)
                writer.writerow(source.columns)
                for number, changed in found.items():
                    row = {**FILLED[name], source.key: number, **changed}
                    writer.writerow([row.get(c, "") for c in source.columns])
            sources[name] = {"columns": list(source.columns), "rows": len(found),
                             "files": {part.name: hashlib.sha256(part.read_bytes()).hexdigest()}}
        (tmp_path / "raw" / day / "manifest.json").write_text(json.dumps({"day": day, "sources": sources}))
    return save
