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

DUE_SOON_DAYS = 30
SETTLING_MONTHS = 6  # orders take months to finish; newer months always look too cheap (docs/DATA_REPORT.md)


@dataclass(frozen=True)
class Settings:
    env: str         # "local": Parquet folders; "databricks": Delta tables
    raw_dir: str     # the downloaded copies, one folder per day
    table_root: str  # local: a folder; databricks: "catalog.schema"

    def table_ref(self, name: str) -> str:
        return str(Path(self.table_root) / name) if self.env == "local" else f"{self.table_root}.{name}"


def local_settings(base: Path | None = None) -> Settings:
    base = base or RAW.parent
    return Settings("local", str(base / "raw"), str(base / "tables"))


def databricks_settings(catalog: str = "workspace", schema: str = "property") -> Settings:
    return Settings("databricks", f"/Volumes/{catalog}/{schema}/raw/copies", f"{catalog}.{schema}")
