"""What the assistant may query, and what each column means. The rules come from docs/DATA_REPORT.md."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date
from functools import cache
from importlib import resources

from property_platform.config import DUE_SOON_DAYS, SETTLING_MONTHS

# The city's codes, spelled out by the pipeline (clean.WORK_TYPES, which needs Spark). STOPAG has no known meaning.
WORK_TYPES = ("General repairs", "Lead paint removal", "Plumbing", "Heating", "Electrical work", "Elevators", "Pest control",
              "Asbestos removal", "Demolition", "Utility bills", "Other", "STOPAG")
CHANGES = ("new", "closed", "reopened", "due date moved", "owner reported a repair", "danger level changed",
           "no longer listed", "listed again")
DANGER = "STRING: 'C' immediately hazardous, 'B' hazardous, 'A' not hazardous, 'I' information only"
BOARD = "STRING, community board (district) number '1' to '12', no zeros in front; '0' or 'unknown' when not known"


@cache
def categories() -> tuple[str, ...]:
    text = resources.files("property_platform").joinpath("order_categories.csv").read_text(encoding="utf-8-sig")
    return tuple(sorted({row["category"] for row in csv.DictReader(text.splitlines()) if row["category"]}))


@dataclass(frozen=True)
class Table:
    grain: str
    columns: dict[str, str]


TABLES: dict[str, Table] = {
    "gold_overdue_by_building": Table("one row per building and danger_class, on the newest day only", {
        "building_id": "STRING", "danger_class": DANGER, "overdue": "BIGINT, overdue violations",
        "overdue_owner_reported": "BIGINT, of those, how many have a repair reported by the owner",
        "due_soon": f"BIGINT, open violations that fall due in the next {DUE_SOON_DAYS} days",
        "oldest_due_date": "DATE", "address": "STRING, upper case, house number and full street name such as "
        "'1920 OSBORNE PLACE' (AVENUE, STREET and PLACE are written out)", "zip": "STRING", "community_board": BOARD,
        "homes": "INT, homes in the building, repeated on each danger_class row",
        "lifecycle": "STRING: Building, UnderConstruction, Land or Demolished", "copy_day": "DATE, the newest day"}),
    "gold_overdue_by_category": Table("one row per category and danger_class, on the newest day only", {
        "category": "STRING, kind of repair, one of the categories listed below", "danger_class": DANGER,
        "overdue": "BIGINT", "overdue_owner_reported": "BIGINT", "due_soon": "BIGINT", "oldest_due_date": "DATE",
        "copy_day": "DATE, the newest day"}),
    "gold_overdue_by_copy": Table("one row per copy_day and danger_class: the only table with the trend over time", {
        "copy_day": "DATE", "danger_class": DANGER, "open": "BIGINT, all open violations, overdue or not",
        "overdue": "BIGINT", "overdue_owner_reported": "BIGINT"}),
    "gold_violation_changes": Table("one row per copy_day, danger_class and change: what happened since the day before", {
        "copy_day": "DATE", "danger_class": DANGER, "change": "STRING, one of: " + ", ".join(CHANGES),
        "violations": "BIGINT"}),
    "gold_monthly_cost": Table("one row per month, work_type and community_board", {
        "month": "DATE, first day of the month the order was created", "work_type": "STRING, one of: " + ", ".join(WORK_TYPES),
        "community_board": BOARD, "orders": "BIGINT, completed orders", "cost": "DECIMAL, US dollars",
        "is_demolition": "BOOLEAN", "is_settled": "BOOLEAN, false for the newest months, whose cost will still rise"}),
    "gold_cost_changes": Table("one row per settled month and work_type: the change against the month before", {
        "month": "DATE, first day of the month", "work_type": "STRING, as in gold_monthly_cost",
        "cost": "DECIMAL, US dollars", "previous_cost": "DECIMAL, US dollars, the month before",
        "change": "DECIMAL, US dollars, cost minus previous_cost", "is_demolition": "BOOLEAN"}),
}

DEFINITIONS: dict[str, str] = {
    "overdue": "Overdue: the violation is open in the city's records and its due date has passed. Some were probably "
               "repaired without the city being told.",
    "overdue_owner_reported": "Owner reported a repair: the owner told the city at some point, but the violation is still "
                              "open. The report may be late, refused or not checked yet.",
    "due_soon": f"Falls due soon: open, with a due date in the next {DUE_SOON_DAYS} days.",
    "open": "Open: not closed by the city, whether or not it is overdue.",
    "danger_class": "Danger level: C is immediately hazardous, B is hazardous, A is not hazardous, I is information only.",
    "cost": "Cost: the agreed amount of completed contractor orders, in the month the order was created. The city ordered "
            "this work. Repairs that owners arranged themselves are not included.",
    "orders": "Orders: completed contractor orders that count as cost. $1 placeholder orders are left out.",
    "community_board": "Community board: one of the 12 districts of the Bronx.",
    "is_demolition": "Demolitions are few and very expensive, so one can swamp all other work in a month.",
    "is_settled": f"Settled: at least {SETTLING_MONTHS} months before the newest day, so most orders have been completed.",
    "violations": "Changes: found by comparing the city's records on two days. One violation can count under several changes.",
}
DEFINITIONS["change"] = DEFINITIONS["previous_cost"] = DEFINITIONS["cost"]


@dataclass(frozen=True)
class DataFacts:
    """What the tables cover now. They change every day, so this is read from them and never written down."""
    copy_day: date
    copies: int
    first_month: date
    last_settled: date
    last_month: date


def describe_tables() -> str:
    parts = []
    for name, table in TABLES.items():
        columns = "\n".join(f"  - {column}: {meaning}" for column, meaning in table.columns.items())
        parts.append(f"{name} ({table.grain})\n{columns}")
    return "\n\n".join(parts)
