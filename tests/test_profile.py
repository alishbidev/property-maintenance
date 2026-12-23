"""The study's rules on a handful of rows with known answers."""

import csv
from pathlib import Path

import pandas as pd
import pytest

from property_platform import profile
from property_platform.sources import SINCE, SOURCES

TODAY = pd.Timestamp("2026-01-10")


def violation(status, due, new_due=None, kind="C", certified=None, building="1"):
    return {"violationid": "1", "buildingid": building, "class": kind, "inspectiondate": pd.Timestamp("2025-12-01"),
            "originalcorrectbydate": pd.Timestamp(due) if due else pd.NaT,
            "newcorrectbydate": pd.Timestamp(new_due) if new_due else pd.NaT,
            "certifieddate": pd.Timestamp(certified) if certified else pd.NaT, "currentstatus": "NOV SENT OUT",
            "currentstatusdate": pd.Timestamp("2025-12-20"), "violationstatus": status, "ordernumber": "508"}


def test_overdue_uses_the_postponed_date_and_only_open_violations():
    rows = pd.DataFrame([violation("Open", "2026-01-09"), violation("Open", "2026-01-10"), violation("Close", "2025-12-05"),
                         violation("Open", "2025-12-05", new_due="2026-02-01"), violation("Open", None, kind="I"),
                         violation("Open", "2025-12-05", certified="2025-12-04", building="2")])
    found = profile.violations(rows, TODAY)
    assert found["late"] == 2 and found["late_but_certified"] == 1 and found["late_buildings"] == 2
    assert found["open_not_due"] == 2 and found["due_in_next_30_days"] == 2


def test_cost_counts_completed_orders_only():
    def order(reason, award, change=0.0, month="2025-05"):
        return {"omoid": "1", "omostatusreason": reason, "omoawardamount": award, "netchangeorders": change,
                "omocreatedate": pd.Timestamp(f"{month}-02"), "omoawarddate": pd.Timestamp(f"{month}-04"),
                "worktypegeneral": "GC", "servicechargeflag": "False", "isaep": None}
    found = profile.orders(pd.DataFrame([order("OMO Completed", 100.0), order("OMO Completed", 50.0, -10.0, "2025-06"),
                                         order("No Access", 900.0), order(None, 70.0)]))
    assert found["completed_final"] == 140 and found["cost_by_month"] == {"2025-05": 100.0, "2025-06": 40.0}


def test_recent_and_older_violations_never_overlap():
    recent, older = (SOURCES[n].where("2026-01-10") for n in ("violations", "older_open_violations"))
    assert f"inspectiondate >= '{SINCE}'" in recent and f"inspectiondate < '{SINCE}'" in older
    assert "violationstatus = 'Open'" in older


def test_every_date_and_amount_column_is_downloaded():
    for name, source in SOURCES.items():
        assert set(profile.DATES[name]) | set(profile.AMOUNTS.get(name, [])) <= set(source.columns)


@pytest.mark.parametrize("number", ["508", "550"])
def test_category_list_has_one_row_per_order_number(number):
    with open(Path(__file__).parents[1] / "reference" / "order_categories.csv", encoding="utf-8") as file:
        numbers = [row["order_number"] for row in csv.DictReader(file)]
    assert len(numbers) == len(set(numbers)) and number in numbers
