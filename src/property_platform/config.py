"""Where tables live, and the few numbers the business rules depend on."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from property_platform.download import RAW

VIOLATIONS = "silver_violations"
PROBLEMS = "silver_problems"
ORDERS = "silver_repair_orders"
BUILDINGS = "silver_buildings"
VIOLATION_HISTORY = "history_violations"
PROBLEM_HISTORY = "history_problems"
ORDER_HISTORY = "history_repair_orders"
OVERDUE_BY_BUILDING = "gold_overdue_by_building"
OVERDUE_BY_CATEGORY = "gold_overdue_by_category"
OVERDUE_BY_COPY = "gold_overdue_by_copy"
VIOLATION_CHANGES = "gold_violation_changes"
MONTHLY_COST = "gold_monthly_cost"
COST_CHANGES = "gold_cost_changes"
COPIES = "loaded_copies"
RUNS = "pipeline_runs"
WEATHER = "silver_weather"
HEAT_BY_DAY = "gold_heat_by_day"
HEAT_BY_MONTH = "gold_heat_by_month"

DUE_SOON_DAYS = 30
SETTLING_MONTHS = 6  # orders take months to finish; newer months always look too cheap (docs/DATA_REPORT.md)


@dataclass(frozen=True)
class Settings:
    env: str         # "local": Parquet folders; "databricks" and "fabric": Delta tables
    raw_dir: str     # the downloaded copies, one folder per day
    table_root: str  # local: a folder; databricks: "catalog.schema"; fabric: "schema"

    @property
    def managed(self) -> bool:
        """The platform keeps the tables, as Delta. Otherwise they are our own Parquet folders."""
        return self.env != "local"

    @property
    def weather_dir(self) -> Path:
        return Path(self.raw_dir).parent / "weather"

    def table_ref(self, name: str) -> str:
        return str(Path(self.table_root) / name) if self.env == "local" else f"{self.table_root}.{name}"


def local_settings(base: Path | None = None) -> Settings:
    base = base or RAW.parent
    return Settings("local", str(base / "raw"), str(base / "tables"))


def databricks_settings(catalog: str = "workspace", schema: str = "property") -> Settings:
    return Settings("databricks", f"/Volumes/{catalog}/{schema}/raw/copies", f"{catalog}.{schema}")


def fabric_settings(schema: str = "property", files: str = "/lakehouse/default/Files") -> Settings:
    """The lakehouse attached to the notebook. It must have been created with lakehouse schemas."""
    return Settings("fabric", f"{files}/raw/copies", schema)
