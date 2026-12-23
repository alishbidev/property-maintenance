"""Whole loads of small copies with known answers, one after another like real days."""

from datetime import date
from decimal import Decimal

import pytest

from property_platform import config, pipeline, storage
from property_platform.__main__ import show, totals
from property_platform.quality import QualityGateError

DONE = {"violationstatus": "Close", "currentstatus": "VIOLATION CLOSED"}
FIRST, SECOND, THIRD = "2026-01-10", "2026-01-21", "2026-02-01"
ONE = {"1": {},                                                       # overdue, repaired before the second copy
       "2": {"originalcorrectbydate": "2026-01-20T00:00:00.000"},      # falls due between the copies, nothing else changes
       "3": DONE,                                                     # reopened later
       "4": {"class": "B", "newcorrectbydate": "2026-03-01T00:00:00.000"},  # postponed, so not overdue
       "5": {"class": "I", "originalcorrectbydate": ""}}
TWO = {**ONE, "1": DONE, "3": {}, "5": {**ONE["5"], "class": "A"},
       "4": {**ONE["4"], "certifieddate": "2026-01-15T00:00:00.000", "newcorrectbydate": "2026-04-01T00:00:00.000"},
       "6": {"buildingid": "77"}}                                     # new, in a building the city doesn't list


@pytest.fixture
def read(spark, settings):
    def _read(name, *order):
        rows = [r.asDict() for r in storage.read_table(spark, settings, name).collect()]
        return sorted(rows, key=lambda r: [str(r[c]) for c in order or r])
    return _read


def overdue(read):
    return {(str(r["copy_day"]), r["danger_class"]): (r["open"], r["overdue"], r["overdue_owner_reported"])
            for r in read(config.OVERDUE_BY_COPY, "copy_day")}


def versions(read, number):
    return [(str(r["valid_from"]), r["valid_to"] and str(r["valid_to"]), r["ended_by"], r["status"])
            for r in read(config.VIOLATION_HISTORY, "violation_id", "valid_from") if r["violation_id"] == number]


def test_three_copies(spark, settings, save_copy, read):
    save_copy(FIRST, violations=ONE, older_open_violations={"800": {}, "801": {}})
    pipeline.load(spark, settings, FIRST)
    assert overdue(read) == {(FIRST, "C"): (4, 3, 0), (FIRST, "B"): (1, 0, 0), (FIRST, "I"): (1, 0, 0)}
    assert read(config.VIOLATION_CHANGES, "change") == []
    assert "that needs a second copy" in show(spark, settings)

    save_copy(SECOND, violations=TWO, older_open_violations={"800": {}})
    pipeline.load(spark, settings, SECOND)
    first_part = {k: v for k, v in overdue(read).items() if k[0] == FIRST}
    assert first_part == {(FIRST, "C"): (4, 3, 0), (FIRST, "B"): (1, 0, 0), (FIRST, "I"): (1, 0, 0)}, "the past must not change"
    # 2 is overdue now although the city changed nothing; 1 was repaired; 801 left the list of open violations
    assert overdue(read)[(SECOND, "C")] == (4, 4, 0)
    assert versions(read, "1") == [(FIRST, SECOND, "changed", "Open"), (SECOND, None, None, "Close")]
    assert versions(read, "2") == [(FIRST, None, None, "Open")]
    assert versions(read, "801") == [(FIRST, SECOND, "not listed", "Open")]
    changes = {(r["change"], r["danger_class"]): r["violations"] for r in read(config.VIOLATION_CHANGES, "change")}
    assert changes == {("closed", "C"): 1, ("reopened", "C"): 1, ("new", "C"): 1, ("no longer listed", "C"): 1,
                       ("due date moved", "B"): 1, ("owner reported a repair", "B"): 1, ("danger level changed", "A"): 1}
    lost = [r for r in read(config.OVERDUE_BY_BUILDING, "building_id") if r["building_id"] == "77"]
    assert [(r["overdue"], r["address"]) for r in lost] == [(1, None)]
    assert "no longer listed" in show(spark, settings)

    # The same copy again gives the same tables
    names = (config.VIOLATION_HISTORY, config.ORDER_HISTORY, config.PROBLEM_HISTORY, config.OVERDUE_BY_COPY,
             config.VIOLATION_CHANGES)
    before = {name: sorted(map(str, read(name))) for name in names}
    pipeline.load(spark, settings, SECOND)
    assert {name: sorted(map(str, read(name))) for name in names} == before

    save_copy(THIRD, violations=TWO, older_open_violations={"800": {}, "801": {}})
    pipeline.load(spark, settings, THIRD)
    assert versions(read, "801") == [(FIRST, SECOND, "not listed", "Open"), (THIRD, None, None, "Open")]
    third = {(r["change"]): r["violations"] for r in read(config.VIOLATION_CHANGES, "change") if str(r["copy_day"]) == THIRD}
    assert third == {"listed again": 1}

    with pytest.raises(ValueError, match="older one"):
        pipeline.load(spark, settings, FIRST)
    runs = read(config.RUNS, "started_at")
    assert [r["status"] for r in runs] == ["succeeded"] * 4 + ["failed"] and runs[-1]["failed_stage"] == "copy"


def test_catch_up_loads_what_is_waiting_and_rebuild_starts_over(spark, settings, save_copy, read):
    save_copy(FIRST, violations=ONE)
    save_copy(SECOND, violations=TWO)
    assert [r.copy_day for r in pipeline.catch_up(spark, settings)] == [FIRST, SECOND]
    before = sorted(map(str, read(config.VIOLATION_HISTORY)))
    assert len(before) == 11  # seven violations, of which four changed
    assert [r.copy_day for r in pipeline.catch_up(spark, settings, rebuild=True)] == [FIRST, SECOND]
    assert sorted(map(str, read(config.VIOLATION_HISTORY))) == before
    assert [str(r["copy_day"]) for r in read(config.COPIES)] == [FIRST, SECOND]
    assert [r.copy_day for r in pipeline.catch_up(spark, settings)] == [SECOND], "nothing waiting: the newest again"
    assert totals(spark, settings).count("\n") == 13


def order(amount, created, **changed):
    return {"omoawardamount": str(amount), "omocreatedate": f"{created}T00:00:00.000", **changed}


def test_cost_counts_completed_contractor_orders_and_explains_changes(spark, settings, save_copy, read):
    save_copy("2025-12-23", contractor_orders={
        "1": order(100.25, "2025-04-02"), "2": order(50, "2025-04-30", netchangeorders="-10.05"),
        "3": order(900, "2025-04-03", omostatusreason="No Access"), "4": order(70, "2025-04-03", omostatusreason=""),
        "5": order(1, "2025-04-03", worktypegeneral="UTIL"), "6": order(500, "2025-06-05", worktypegeneral="DEMOL"),
        "7": order(30, "2025-07-01"), "8": order(20, "2025-06-01", buildingid="77", worktypegeneral="NEWCODE")})
    pipeline.load(spark, settings, "2025-12-23")
    cost = read(config.MONTHLY_COST, "month", "work_type")
    assert [(str(r["month"]), r["work_type"], r["community_board"], r["orders"], r["cost"], r["is_settled"]) for r in cost] == [
        ("2025-04-01", "General repairs", "1", 2, Decimal("140.20"), True),
        ("2025-06-01", "Demolition", "1", 1, Decimal("500.00"), True),
        ("2025-06-01", "NEWCODE", "unknown", 1, Decimal("20.00"), True),
        ("2025-07-01", "General repairs", "1", 1, Decimal("30.00"), False)]
    changes = [(str(r["month"]), r["work_type"], r["change"], r["is_demolition"]) for r in
               read(config.COST_CHANGES, "month", "work_type")]
    assert changes == [("2025-05-01", "General repairs", Decimal("-140.20"), False),  # a month without orders still counts
                       ("2025-06-01", "Demolition", Decimal("500.00"), True),
                       ("2025-06-01", "NEWCODE", Decimal("20.00"), False)]
    assert read(config.BUILDINGS, "building_id")[0]["address"] == '10 MAIN, "UPPER" STREET'


BAD = {"901": ({"class": "X"}, "danger_class_unknown status=FAIL observed=2"), "902": ({"class": ""}, "danger_class_unknown"),
       "903": ({"violationstatus": "Pending"}, "status_unknown status=FAIL observed=1"),
       "904": ({"inspectiondate": "soon"}, "inspection_date_unreadable status=FAIL observed=1"),
       "905": ({"newcorrectbydate": "2026-13-45"}, "unreadable_values status=FAIL observed=1")}


def test_bad_values_stop_the_load_and_keep_the_old_tables(spark, settings, save_copy, read):
    save_copy(FIRST)
    pipeline.load(spark, settings, FIRST)
    before = {name: read(name) for name in (config.VIOLATIONS, config.VIOLATION_HISTORY, config.OVERDUE_BY_BUILDING)}
    save_copy(SECOND, violations={"900": {}, **{number: row for number, (row, _) in BAD.items()}})
    with pytest.raises(QualityGateError) as stopped:
        pipeline.load(spark, settings, SECOND)
    for _, message in BAD.values():
        assert f"violations_{message}" in str(stopped.value)
    assert {name: read(name) for name in before} == before
    assert pipeline.loaded_days(spark, settings) == [date.fromisoformat(FIRST)]


def test_a_number_in_both_violation_lists_is_refused(spark, settings, save_copy):
    save_copy(FIRST, violations={"800": {}})
    with pytest.raises(QualityGateError, match="violations_key_unique_and_filled"):
        pipeline.load(spark, settings, FIRST)


def test_a_damaged_copy_is_refused(spark, settings, save_copy, tmp_path):
    save_copy(FIRST)
    (tmp_path / "raw" / FIRST / "problems" / "part-0001.csv.gz").write_bytes(b"")
    with pytest.raises(ValueError, match="damaged: problems/part-0001.csv.gz: changed"):
        pipeline.load(spark, settings, FIRST)
