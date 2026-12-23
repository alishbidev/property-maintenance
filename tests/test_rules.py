from datetime import date

import pytest

from property_platform.quality import _month_before
from property_platform.results import last_settled_month


@pytest.mark.parametrize("day,month", [("2026-12-23", "2026-06-01"), ("2026-06-01", "2025-12-01"), ("2026-07-31", "2026-01-01")])
def test_last_settled_month(day, month):
    assert last_settled_month(date.fromisoformat(day)) == date.fromisoformat(month)


def test_month_before():
    assert _month_before(date(2026, 1, 1)) == date(2025, 12, 1) and _month_before(date(2026, 12, 1)) == date(2026, 11, 1)
