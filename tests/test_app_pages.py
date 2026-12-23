"""Opens each page with figures we make up, so no login or network is needed."""

import sys
from datetime import date
from pathlib import Path

import pytest

from property_ai.catalog import DataFacts
from property_ai.clients import QueryResult

testing = pytest.importorskip("streamlit.testing.v1")
PAGES = Path(__file__).resolve().parents[1] / "apps" / "property"
FEB, MAR = "2026-02-01", "2026-03-01"
DAYS = ("2026-12-22", "2026-12-23")


class Warehouse:
    """Answers by what the query asks for."""

    def run(self, sql):
        found = {
            "AS buildings FROM": [[DAYS[1], "C", 5, 1, 2, 3]],
            "gold_overdue_by_copy": [[DAYS[0], "C", 9], [DAYS[1], "C", 5]], "COUNT(DISTINCT building_id)": [[3]],
            "gold_violation_changes": [[DAYS[1], "closed", 4]],
            "due_soon, oldest_due_date": [["1 MAIN STREET", "5", 10, 5, 1, 2, "2025-01-01"]],
            "due_soon, overdue": [["1 MAIN STREET", "5", 10, 2, 5]], "gold_overdue_by_category": [["PLUMBING", 5, 1, 2]],
            "SUM(change)": [[MAR, 20_000]], "is_demolition, SUM(cost)": [[FEB, "false", 100.0], [MAR, "false", 300.0]],
            "CAST(change * 100": [["Plumbing", 20_000]],
            "work_type, community_board": [[FEB, "Plumbing", "1", 10_000, 2], [MAR, "Plumbing", "1", 30_000, 3]]}
        return QueryResult([], next(rows for part, rows in found.items() if part in sql))


def open_page(name, monkeypatch, connection=None):
    monkeypatch.syspath_prepend(str(PAGES))
    for module in ("shared",):
        sys.modules.pop(module, None)
    import streamlit
    streamlit.cache_data.clear()
    import shared
    monkeypatch.setattr(shared, "connection", connection or (lambda: (None, None, Warehouse())))
    monkeypatch.setattr(shared, "facts", lambda: DataFacts(date(2026, 12, 23), 2, date(2024, 1, 1), date(2026, 6, 1),
                                                           date(2026, 12, 1)))
    page = testing.AppTest.from_file(str(PAGES / f"{name}.py"), default_timeout=30).run()
    assert not page.exception, page.exception
    return page


def words(page):
    return " ".join(str(part.value) for kind in (page.markdown, page.caption, page.info, page.subheader, page.error)
                    for part in kind)


def test_late_repairs(monkeypatch):
    page = open_page("late_repairs", monkeypatch)
    assert "5 violations are overdue in 3 buildings on 2026-12-23" in words(page)
    assert "What changed by 2026-12-23" in words(page)


def test_cost_changes(monkeypatch):
    page = open_page("cost_changes", monkeypatch)
    assert "rose by \\$200 (200.0%), from \\$100 in February 2026 to \\$300 in March 2026" in words(page)
    assert "Months after June 2026 are left out" in words(page)


def test_ask_opens_without_reading_anything(monkeypatch):
    assert not open_page("ask", monkeypatch).error


def test_failed_runs_lists_only_this_project(monkeypatch):
    from property_ai import evidence
    runs = [evidence.FailedRun(1, "property-daily", "load", "today"), evidence.FailedRun(2, "another-job", "x", "today")]
    monkeypatch.setattr(evidence, "recent_failures", lambda client, limit: runs)
    page = open_page("failed_runs", monkeypatch)
    assert page.selectbox[0].options == ["today · property-daily · load"]
    monkeypatch.setattr(evidence, "recent_failures", lambda client, limit: runs[1:])
    assert "None of this project's jobs failed" in open_page("failed_runs", monkeypatch).success[0].value


def test_documents_opens(monkeypatch):
    assert not open_page("documents", monkeypatch).error


@pytest.mark.parametrize("name", ["late_repairs", "cost_changes", "failed_runs"])
def test_a_lost_connection_is_explained(name, monkeypatch):
    def broken():
        raise ConnectionError
    assert "Can't read from Databricks" in words(open_page(name, monkeypatch, broken))
