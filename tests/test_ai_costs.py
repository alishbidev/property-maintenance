from datetime import date

import pytest

from property_ai.clients import QueryResult
from property_ai.costs import NotReconciled, analyse, changes_by_month, earlier, headline, summary
from property_ai.late import NotReconciled as TablesDiffer
from property_ai.late import overview, worst_buildings

FEB, MAR = "2026-02-01", "2026-03-01"


class Warehouse:
    def __init__(self, *results):
        self.results, self.ran = list(results), []

    def run(self, sql):
        self.ran.append(sql)
        return QueryResult([], self.results.pop(0))


def analysed(rows, published):
    return analyse(Warehouse(rows, published), date(2026, 3, 1), "t")


def test_a_rise_is_split_into_parts_that_add_up():
    a = analysed([[FEB, "Plumbing", "1", 10_000, 2], [MAR, "Plumbing", "1", 30_000, 3], [FEB, "Heating", "2", 25_000, 1],
                  [MAR, "Heating", "unknown", 20_000, 1], [MAR, "Elevators", "2", 10_050, 1]],
                 [["Plumbing", 20_000], ["Heating", -5_000], ["Elevators", 10_050]])
    assert a.total.change == 25_050 == sum(k.change for k in a.kinds) == sum(d.change for d in a.districts)
    assert [k.name for k in a.kinds] == ["Plumbing", "Elevators", "Heating"]
    assert {d.name: d.change for d in a.districts} == {
        "Community board 1": 20_000, "Community board 2": -14_950, "District not known": 20_000}
    assert headline(a) == "Repair cost rose by $250 (71.6%), from $350 in February 2026 to $600 in March 2026."
    assert summary(a) == ("The largest driver was plumbing, which rose by $200. Also up: elevators ($100). "
                          "The other way: heating ($50).")


def test_the_driver_goes_the_same_way_as_the_total_and_demolitions_stand_apart():
    a = analysed([[FEB, "Demolition", "1", 500_000, 1], [MAR, "Demolition", "1", 0, 0], [FEB, "Heating", "1", 100, 1],
                  [MAR, "Heating", "1", 200_100, 4]], [["Demolition", -500_000], ["Heating", 200_000]])
    text = summary(a)
    assert text.startswith("The largest driver was demolition, which fell by $5,000. The other way: heating ($2,000).")
    assert text.endswith("Without them, repair cost rose by $2,000.")


def test_moves_that_cancel_out_have_no_driver():
    a = analysed([[FEB, "Heating", "1", 100_000, 1], [MAR, "Heating", "1", 50_000, 1], [FEB, "Plumbing", "1", 50_000, 1],
                  [MAR, "Plumbing", "1", 100_001, 1]], [["Heating", -50_000], ["Plumbing", 50_001]])
    assert "hardly changed" in headline(a)
    assert summary(a) == "The moves cancelled each other out. Up: plumbing ($500). Down: heating ($500)."


def test_figures_that_do_not_match_are_never_shown():
    with pytest.raises(NotReconciled):
        analysed([[FEB, "Heating", "1", 100, 1], [MAR, "Heating", "1", 300, 1]], [["Heating", 201]])
    with pytest.raises(ValueError, match="no settled change"):
        analysed([[MAR, "Heating", "1", 300, 1]], [])


def test_months():
    assert (earlier(date(2026, 1, 1)), earlier(date(2026, 12, 1))) == (date(2025, 12, 1), date(2026, 11, 1))
    assert changes_by_month(Warehouse([[MAR, 5]])) == [(date(2026, 3, 1), 5)]


def test_late_repairs_add_up_or_are_not_shown():
    levels = [["2026-12-23", "B", 7, 1, 2, 3], ["2026-12-23", "C", 5, 0, 1, 2], ["2026-12-23", "A", 0, 0, 4, 0]]
    trend = [["2026-12-22", "C", 9], ["2026-12-23", "B", 7], ["2026-12-23", "C", 5]]
    found = overview(Warehouse(levels, trend, [[4]], []))
    assert [x.danger_class for x in found.levels] == ["C", "B", "A"]
    assert (found.total("overdue"), found.total("due_soon"), found.buildings) == (12, 7, 4)
    with pytest.raises(TablesDiffer):
        overview(Warehouse(levels, [["2026-12-23", "B", 7], ["2026-12-23", "C", 6]], [[4]], []))
    with pytest.raises(ValueError):
        worst_buildings(Warehouse([]), "C' OR 1=1 --")
