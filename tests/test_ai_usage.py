"""Usage figures: reconciliation, running time, savings, estimate, and what the page shows. No Databricks needed."""

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from property_ai import usage
from property_ai.clients import QueryResult

PAGE = Path(__file__).resolve().parents[1] / "apps" / "property" / "usage_cost.py"
START = datetime(2026, 1, 1, 9, tzinfo=UTC).timestamp()
MINUTE = 60


def bill(product, quantity, cost, name="", run="", day="2026-01-01", records=1, unpriced=0):
    return {"day": day, "product": product, "name": name, "run": run, "unit": "DBU", "kind": "X", "quantity": quantity,
            "cost": cost, "records": records, "unpriced": unpriced}


def query(start, end, busy=6.0, w="w1"):
    return {"w": w, "started": START + start * MINUTE, "ended": START + end * MINUTE, "busy": busy, "n": 1}


def raw(**changes):
    """Two one-minute stretches of queries, 30 minutes apart, with a 10-minute stop: on for 11 minutes twice."""
    found = {
        "billing": [bill("SQL", 2.0, 1.4, records=3), bill("JOBS", 1.0, 0.35, "[dev someone] property-daily", "r1"),
                    bill("JOBS", 1.0, 0.35, "property-daily", "r2"), bill("MODEL_SERVING", 1.0, 0.07, "model-a")],
        "total": [{"records": 6, "until": "2026-01-01 12:00:00", "database_units": 2.0,
                   "database_until": "2026-01-01T12:00:00Z"}],
        "events": [{"warehouse_id": "w1", "event_type": kind, "at": START + at * MINUTE} for kind, at in
                   [("STARTING", 0), ("RUNNING", 0), ("STOPPING", 11), ("STOPPED", 11),
                    ("STARTING", 31), ("RUNNING", 31), ("STOPPED", 42)]],
        "warehouses": [{"warehouse_id": "w1", "minutes": 10, "size": "2X_SMALL"}],
        "queries": [query(0, 1), query(31, 32)],
        "ai": [{"day": "2026-01-01", "model": "model-a", "requests": 5, "tokens": 140_000, "refused": 0},
               {"day": "2026-01-02", "model": "model-a", "requests": 5, "tokens": 999_999, "refused": 0}],
        "runs": [{"run": "r1", "result": "SUCCEEDED", "minutes": 2.0}, {"run": "r2", "result": "ERROR", "minutes": 1.0}]}
    return {**found, **changes}


def summary(**changes):
    return usage.summarize(raw(**changes), datetime(2026, 1, 2, tzinfo=UTC))


def test_costs_add_up_and_user_names_are_removed():
    found = summary()
    assert sum(r["cost"] for r in found["costs"]) == pytest.approx(2.17)
    assert {r["name"] for r in found["costs"] if r["area"] == "Jobs"} == {"property-daily"}
    assert "someone" not in json.dumps(found)


def test_records_that_do_not_reconcile_are_refused():
    with pytest.raises(ValueError, match="don't match"):
        summary(billing=raw()["billing"][1:])


def test_records_without_a_price_are_counted():
    billing = [bill("SQL", 2.0, None, records=6, unpriced=6)]
    found = summary(billing=billing)
    assert found["unpriced_records"] == 6 and found["costs"][0]["cost"] == 0


def test_overlapping_queries_are_counted_once():
    assert usage.merge([(5, 9), (0, 6), (20, 21)]) == [(0, 9), (20, 21)]


def test_calculated_running_time_matches_the_recorded_one():
    database = summary()["database"]
    assert database["hours_on"] == database["calculated_hours_on"] == pytest.approx(22 / 60, abs=0.001)
    assert database["shorter_hours_on"] == pytest.approx(12 / 60, abs=0.001)
    assert database["saved_pct"] == pytest.approx(45.5, abs=0.1)
    assert database["cost_per_hour"] == pytest.approx(1.4 / (22 / 60), abs=0.01)


def test_time_that_is_not_billed_yet_is_left_out():
    later = raw()["queries"] + [query(600, 700)]
    assert summary(queries=later)["database"] == summary()["database"]


def test_database_still_running_counts_up_to_the_end():
    events = [{"event_type": "STARTING", "at": 0}, {"event_type": "STOPPED", "at": 10}, {"event_type": "STARTING", "at": 20}]
    assert usage.running_periods(events, 50) == [(0, 10), (20, 50)]


@pytest.mark.parametrize("changes", [
    {"queries": []}, {"warehouses": []}, {"events": []}, {"queries": [query(0, 1), query(2, 3, w="w2")]}])
def test_no_database_figures_when_they_cannot_be_worked_out(changes):
    assert summary(**changes)["database"] is None


def test_model_price_uses_billed_days_only():
    assert summary()["model_price_per_million_tokens"] == {"model-a": pytest.approx(0.5)}


def test_suggestions_state_their_figures():
    found = usage.suggestions(summary())
    assert [s["title"] for s in found] == ["Let the database stop after 5 minutes instead of 10",
                                           "Look at the job runs that failed"]
    assert found[0]["saving"] == pytest.approx(1.4 * 0.455, abs=0.001) and "22 minutes" in found[0]["why"]
    assert "needs a paid account" in found[0]["how"]
    assert found[1]["saving"] == pytest.approx(0.35) and "1 of 2 runs failed" in found[1]["why"]


def test_no_suggestion_without_a_worthwhile_saving():
    fine = summary(warehouses=[{"warehouse_id": "w1", "minutes": 5, "size": "2X_SMALL"}],
                   runs=[{"run": r, "result": "SUCCEEDED", "minutes": 1.0} for r in ("r1", "r2")])
    assert usage.suggestions(fine) == []


def test_jumps_need_enough_days():
    costs = [{"day": f"2026-01-{d:02}", "cost": 1.0} for d in range(1, 9)]
    assert usage.jumps(costs[:7]) is None and usage.jumps(costs) == []
    assert usage.jumps(costs + [{"day": "2026-01-09", "cost": 2.5}]) == [{"day": "2026-01-09", "cost": 2.5, "normal": 1.0}]


PLAN = {"days": 20, "visits": 3, "minutes": 10, "questions": 5, "tokens_per_question": 1000, "loads": 1, "model": "model-a"}


def test_monthly_estimate():
    found = summary()
    cost = {r["item"]: r["cost"] for r in usage.monthly_estimate(found, stop_after=10, **PLAN)}
    assert cost["Database"] == pytest.approx(20 * found["database"]["cost_per_hour"])  # 3 visits of 20 minutes a day
    assert cost["Daily load"] == pytest.approx(20 * 0.35)  # only the run that worked
    assert cost["AI model"] == pytest.approx(300 * 1000 * 0.5 / 1e6)


def test_estimate_says_what_it_cannot_know():
    found = summary(queries=[], ai=[], runs=[])
    cost = {r["item"]: r["cost"] for r in usage.monthly_estimate(found, stop_after=10, **PLAN)}
    assert cost["Database"] is None and cost["Daily load"] is None and cost["AI model"] is None


def test_the_database_is_never_on_more_than_24_hours_a_day():
    rows = usage.monthly_estimate(summary(), stop_after=10, **{**PLAN, "visits": 200, "minutes": 480})
    assert rows[0]["basis"] == "480 hours on"


def test_pages_come_from_the_app_log(tmp_path):
    log = tmp_path / "requests.jsonl"
    log.write_text('{"tokens": 100}\n{"kind": "documents", "tokens": 300}\n{"tokens": null}\n', encoding="utf-8")
    assert usage.pages(log) == [{"page": "Project documents", "requests": 1, "tokens": 300},
                                {"page": "Ask your data", "requests": 2, "tokens": 100}]
    assert usage.pages(tmp_path / "none") == []


class FakeWarehouse:
    def __init__(self, rows=None):
        self.rows = rows

    def run(self, sql):
        name = next(n for n, q in usage.QUERIES.items() if q == sql)
        rows = self.rows or raw()[name]
        return QueryResult(columns=list(rows[0]), rows=[list(r.values()) for r in rows], statement_id="x")


def test_refresh_saves_the_summary(tmp_path):
    path = tmp_path / "new" / "usage.json"
    assert usage.refresh(FakeWarehouse(), path) == json.loads(path.read_text(encoding="utf-8"))


def test_refresh_stops_when_records_may_be_cut_off(tmp_path):
    with pytest.raises(ValueError, match="Too many records"):
        usage.refresh(FakeWarehouse([{"a": 1}] * 1000), tmp_path / "usage.json")
    assert not (tmp_path / "usage.json").exists()


def test_old_summary():
    assert not usage.is_old(summary(), date(2026, 1, 4)) and usage.is_old(summary(), date(2026, 1, 5))


@pytest.fixture
def page(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(PAGE.parent))
    file = tmp_path / "usage.json"
    monkeypatch.setattr(usage, "SUMMARY_FILE", file)

    def show(text=None):
        if text is not None:
            file.write_text(text, encoding="utf-8")
        shown = AppTest.from_file(str(PAGE), default_timeout=30).run()
        assert not shown.exception
        return shown
    return show


def test_page_without_a_summary_says_how_to_make_one(page):
    shown = page()
    assert "no usage summary yet" in shown.info[0].value and "usage refresh" in shown.code[0].value and not shown.metric


@pytest.mark.parametrize("text", ["{", "{}", "[]"])
def test_page_with_a_damaged_summary(page, text):
    assert "can't be read" in page(text).error[0].value


def test_page_shows_the_figures_and_follows_the_plan(page):
    shown = page(json.dumps(summary()))
    assert [m.value for m in shown.metric][:3] == ["$2.17", "65%", "1"]
    assert "more than two days old" in shown.warning[0].value
    assert any("own jobs made up \\$0.70" in c.value for c in shown.caption)
    before = shown.metric[3].value
    shown.number_input[1].set_value(0).run()
    assert not shown.exception and shown.metric[3].value != before


def test_page_says_when_the_estimate_is_incomplete(page):
    shown = page(json.dumps(summary(queries=[])))
    assert shown.metric[3].label == "Estimated month, incomplete"


def test_page_warns_about_missing_prices(page):
    shown = page(json.dumps(summary(billing=[bill("SQL", 2.0, None, records=6, unpriced=6)])))
    assert any("no list price" in w.value for w in shown.warning)
