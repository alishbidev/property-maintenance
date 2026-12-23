"""The second source: NOAA's weather next to the city's heating problems. Small days with answers worked out by hand."""

import shutil
from datetime import date, timedelta
from decimal import Decimal

import pytest
from small_copy import save_copy, weather_text

from property_platform import config, pipeline, storage, weather
from property_platform.__main__ import show, totals
from property_platform.quality import QualityGateError

DAY = "2025-02-01"
START = date(2024, 1, 1)


def every_day(until=DAY, **changed):
    """0 to 4 degrees every day, except the days given as d2024_01_05=(low, high)."""
    days = {str(START + timedelta(n)): (0, 4) for n in range((date.fromisoformat(until) - START).days)}
    return days | {name[1:].replace("_", "-"): value for name, value in changed.items()}


def heat(building, received, **changed):
    return {"building_id": building, "received_date": f"{received}T23:30:00.000", "major_category": "HEAT/HOT WATER", **changed}


@pytest.fixture(scope="module")
def loaded_city(spark, tmp_path_factory):
    """Loaded once; every test gets its own copy of the folder."""
    base = tmp_path_factory.mktemp("city")
    save_copy(base, DAY, problems={
        "1": heat("1", "2024-01-05"), "2": heat("1", "2024-01-05", problem_duplicate_flag="Y"),  # one building, one day
        "3": heat("2", "2024-01-05"), "4": heat("1", "2024-01-06"), "5": heat("1", "2024-07-04"),
        "6": heat("1", "2025-01-10"), "7": heat("2", "2025-01-11"), "8": heat("3", "2025-01-12"), "9": heat("3", "2025-01-13"),
        "10": {"building_id": "9", "received_date": "2024-01-05T10:00:00.000"}})  # plumbing, not heat
    pipeline.load(spark, config.local_settings(base), DAY)
    return base


@pytest.fixture
def city(loaded_city, tmp_path):
    shutil.copytree(loaded_city, tmp_path, dirs_exist_ok=True)


def run(spark, settings, text, day=DAY):
    weather.snapshot(day, settings.weather_dir, lambda _: text)
    return weather.load(spark, settings, day)


def rows(spark, settings, name, key):
    return {str(r[key]): r for r in storage.read_table(spark, settings, name).collect()}


def test_buildings_are_counted_and_the_change_adds_up(spark, settings, city):
    before = totals(spark, settings)
    # January 2025 is colder: its 10th to 13th fall in the band of -10 to -5 degrees, with one building each
    cold = {f"d2025_01_{n}": (-9, -5) for n in (10, 11, 12, 13)}
    run(spark, settings, weather_text(every_day(**cold)))
    days = rows(spark, settings, config.HEAT_BY_DAY, "day")
    fifth = days["2024-01-05"]
    assert (fifth.buildings_reporting, fifth.reports, fifth.mean_temp, fifth.temp_band) == (2, 3, Decimal("2.00"), 0)
    assert days["2024-01-07"].buildings_reporting == 0, "a day without reports still counts"
    assert (days["2024-07-04"].buildings_reporting, days["2024-07-04"].usual_at_this_temp) == (1, None)
    assert days["2025-01-10"].temp_band == -10 and days["2025-01-10"].usual_at_this_temp == Decimal("1.00")
    # Other season days at 0 to 4 degrees: 152 in January to May 2024, 92 in autumn, 27 in January 2025, with 3 building-days
    usual = Decimal("0.01")
    assert days["2024-03-01"].usual_at_this_temp == usual
    month = rows(spark, settings, config.HEAT_BY_MONTH, "month")
    january = month["2025-01-01"]
    assert (january.building_days, january.year_before, january.change) == (4, 3, 1)
    assert january.change_from_weather == 4 * 1 + 27 * usual - 31 * usual == Decimal("3.96")
    assert january.change_other == Decimal("-2.96")
    assert month["2024-01-01"].change is None and "2024-07-01" not in month
    assert "January 2025" in show(spark, settings)
    assert totals(spark, settings).startswith(before), "the city's tables must not change"


def test_an_unfinished_month_is_not_compared(spark, settings, city):
    run(spark, settings, weather_text(every_day("2025-01-20")))
    january = rows(spark, settings, config.HEAT_BY_MONTH, "month")["2025-01-01"]
    assert (january.is_complete, january.days, january.change, january.change_from_weather) == (False, 19, None, None)


def test_a_value_noaa_refused_is_left_out(spark, settings, city):
    fifth = 'USW00094728,2024-01-05,0.0,",,W",4,",%s,W,2400"'
    text = weather_text(every_day()).replace(fifth % "", fifth % "I")
    report = run(spark, settings, text)
    assert "2024-01-05" not in rows(spark, settings, config.HEAT_BY_DAY, "day")
    assert any("weather_values_refused_by_noaa status=WARN observed=1" in line for line in report.checks)
    assert any("weather_days_missing status=WARN observed=1" in line for line in report.checks)


@pytest.mark.parametrize(("change", "check"), [
    (("2024-01-05,0.0", "2024-01-06,0.0"), "weather_station_and_day_unique"),
    ((',4,",,W,2400",0,', ',4,",,W,2400",warm,'), "weather_unreadable_values"),
    ((',4,",,W,2400",0,', ',4,",,W,2400",40,'), "weather_impossible_temperatures"),
    (("USW00014732", "USW00000001"), "weather_unknown_station"),
    (("USW00094728,2024-01-01", "USW00014732,2023-12-31"), "weather_starts_on_the_first_day")])
def test_bad_weather_is_found(spark, tmp_path, change, check):
    weather.snapshot(DAY, tmp_path, lambda _: weather_text(every_day("2024-01-10")).replace(*change, 1))
    raw = weather.read(spark, tmp_path, DAY)
    failed = [c.name for c in weather.weather_checks(raw, weather.clean(raw), date.fromisoformat(DAY))
              if c.severity == "error" and not c.passed]
    assert failed == [check]


def test_bad_weather_stops_only_the_weather(spark, settings, city):
    before = totals(spark, settings)
    with pytest.raises(QualityGateError, match="weather_unknown_station"):
        run(spark, settings, weather_text(every_day()).replace("USW00014732", "USW00000001", 1))
    assert totals(spark, settings) == before
    runs = sorted(storage.read_table(spark, settings, config.RUNS).collect(), key=lambda r: r.started_at)
    assert [(r.status, r.failed_stage) for r in runs] == [("succeeded", None), ("failed", "weather")]


def test_the_file_is_kept_once_and_never_shrinks(tmp_path):
    full, calls = weather_text(every_day("2024-01-10")), []

    def get(day):
        calls.append(day)
        return full
    assert weather.snapshot("2024-01-10", tmp_path, get) == weather.snapshot("2024-01-10", tmp_path, get) == 18
    assert calls == ["2024-01-10"]
    with pytest.raises(ValueError, match="fewer than the 18 expected"):
        weather.snapshot("2024-01-11", tmp_path, lambda _: weather_text(every_day("2024-01-05")))
    for wrong in ("", "STATION,DATE,ACMC\n", weather_text({})):
        with pytest.raises(ValueError, match="weather: NOAA"):
            weather.snapshot("2024-01-12", tmp_path, lambda _, text=wrong: text)
    assert [p.name for p in tmp_path.iterdir()] == ["2024-01-10"]


def test_a_changed_file_or_a_missing_copy_is_refused(spark, settings, loaded_city):
    weather.snapshot(DAY, settings.weather_dir, lambda _: weather_text(every_day()))
    with pytest.raises(FileNotFoundError, match="Run the load step first"):
        weather.load(spark, settings, DAY)
    shutil.copytree(loaded_city, settings.weather_dir.parent, dirs_exist_ok=True)
    (settings.weather_dir / DAY / "weather.csv.gz").write_bytes(b"x")
    with pytest.raises(ValueError, match="damaged"):
        weather.load(spark, settings, DAY)
