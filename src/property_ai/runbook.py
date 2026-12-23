"""Known causes of failed runs and what to do about each. The steps shown to the user come from here, not from the AI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cause:
    title: str
    meaning: str  # tells the model when this cause applies
    steps: tuple[str, ...]
    checks: tuple[str, ...] = ()  # a failure of one of these quality checks always means this cause


RERUN = "Run the job again. Loading the same copy twice is safe: it gives the same result."
COPIES = "/Volumes/workspace/property/raw/copies"

CAUSES: dict[str, Cause] = {
    "city_new_code": Cause(
        "The city uses a code we don't know",
        "a danger class or status in the city's records is not one of the agreed values",
        ("Look up the new code in the city's data dictionary (linked in docs/DATA_REPORT.md).",
         "Decide what it means for overdue repairs, then add it to `clean.py` and `quality.py`, with a test.", RERUN),
        ("violations_danger_class_unknown", "violations_status_unknown", "problems_status_unknown")),
    "city_bad_values": Cause(
        "The city's records have missing or impossible values",
        "required values such as the building, a date or an amount are missing, unreadable, negative or repeated",
        ("Find the check that failed in the evidence. It names the table and the value.",
         "Don't remove the check: these rows can't be counted correctly.",
         "Try the next day's copy. If the same check fails again, decide on a rule for these rows and test it."),
        ("violations_key_unique_and_filled", "violations_building_missing", "violations_inspection_date_unreadable",
         "violations_unreadable_values", "problems_key_unique_and_filled", "problems_building_missing",
         "problems_received_date_unreadable", "problems_duplicate_flag_missing", "problems_unreadable_values",
         "orders_key_unique_and_filled", "orders_building_missing", "orders_created_date_unreadable",
         "orders_amount_unreadable", "orders_amount_negative", "orders_unreadable_values", "buildings_key_unique_and_filled",
         "buildings_record_status_missing", "buildings_unreadable_values")),
    "code_error": Cause(
        "A bug in the pipeline code",
        "the code itself is wrong: a programming error such as a function, attribute or name that doesn't exist, or totals "
        "that disagree between tables",
        ("Look at the most recent code change to the stage that failed.",
         "Run the tests: `python -m pytest -q`.", "Fix the code, deploy it, then run the job again."),
        ("violations_rows_match_the_copy", "problems_rows_match_the_copy", "orders_rows_match_the_copy",
         "buildings_rows_match_the_copy",
         *(f"{kind}_history_{check}" for kind in ("violations", "problems", "orders")
           for check in ("one_current_version", "equals_the_copy", "dates_in_order")),
         "overdue_by_building_equals_violations", "overdue_by_category_equals_violations",
         "overdue_by_copy_equals_violations", "overdue_from_history_equals_violations", "monthly_cost_equals_orders",
         "cost_changes_add_up", "heat_by_day_equals_problems", "heat_by_month_equals_days", "heat_changes_add_up")),
    "weather_service": Cause(
        "The weather from NOAA could not be used",
        "the weather step failed while downloading or checking NOAA's data. The city's tables are not affected",
        ("Nothing about overdue repairs or cost is wrong: they were loaded before this step.",
         "Open https://www.ncei.noaa.gov in a browser to see whether it is up. If so, run the job again.",
         "If a check named weather_ failed twice, compare NOAA's answer with `weather.py`."),
        ("weather_station_and_day_unique", "weather_starts_on_the_first_day", "weather_unreadable_values",
         "weather_impossible_temperatures", "weather_unknown_station")),
    "city_unreachable": Cause(
        "The city's website could not be reached",
        "the download failed: no connection, unknown host, time-out, or the site answered that it is busy or broken "
        "(HTTP 429 or 5xx)",
        ("Open https://data.cityofnewyork.us in a browser to see whether it is up.",
         "If it is up, run the job again: it continues where it stopped. If it is down, wait for the next evening's run.")),
    "city_changed": Cause(
        "The city changed its data set",
        "the site answered, but the columns are not the expected ones, or a data set no longer exists (HTTP 404)",
        ("Open the data set on the city's site (links in docs/DATA_REPORT.md) and compare its columns with `sources.py`.",
         "Correct `sources.py` and the cleaning step, run the tests and deploy.", RERUN)),
    "download_incomplete": Cause(
        "The city's records changed during the download",
        "the row counts of the download and the city's site differ, so the copy was not finished",
        (f"Delete the unfinished folder of that day under {COPIES}, then run the job again.",
         "Or do nothing: the next evening's run makes a new copy.")),
    "copy_damaged": Cause(
        "A saved copy is damaged",
        "files of a saved copy are missing, changed or not in its list",
        (f"Find the day in the evidence and look at its folder under {COPIES}.",
         "If you have the same copy on your computer, put it back from there.",
         "Otherwise delete that day's folder and run the job again. The history then skips that day: the city can't "
         "send older days again.")),
    "missing_input": Cause(
        "An earlier step has not produced its table or file",
        "there is no finished copy to load, or a table or file that the step reads does not exist",
        ("Check that the download step ran for the same schema.",
         "Run the whole daily job, not a single step.")),
    "wrong_setting": Cause(
        "A job setting is wrong",
        "a parameter, date, catalog or schema name given to the job is invalid, or an older copy was asked for after a "
        "newer one was loaded",
        ("Compare the job's settings with docs/DATABRICKS.md.",
         "Correct the value and run the job again. To load an older copy, use the rebuild job.")),
    "access_denied": Cause(
        "The job is not allowed to use something",
        "permission denied on a catalog, schema, table or file, or the target is read-only",
        ("Find the object named in the evidence.",
         "Ask its owner for access, or correct the catalog or schema if the job should not be using it.")),
    "package_problem": Cause(
        "The pipeline package could not be installed or imported",
        "the Python wheel or a library could not be installed or imported",
        ("Build and deploy again, as in docs/DATABRICKS.md.",
         "Check that the libraries in `pyproject.toml` match what the code imports.")),
    "out_of_resources": Cause(
        "The job ran out of disk space or memory",
        "no space left on a disk, or not enough memory",
        ("On your computer: free some disk space, or close other programs.",
         "On Databricks: run the job again. If it fails the same way, look for a recent change that reads more data.")),
    "platform_error": Cause(
        "Databricks had an internal problem",
        "the evidence names an internal error, lost connection or time-out inside Databricks itself",
        ("Run the job again.", "If it fails the same way twice, check https://status.databricks.com.")),
    "unknown": Cause(
        "The cause is not clear from the logs",
        "none of the other causes fits, or the message is too vague to say what went wrong (for example a bare RuntimeError)",
        ("Open the run in Databricks and read the full log of the task that failed.",
         "Run the same step on your computer to see the full error: `python -m property_platform load`.")),
}


def cause_for_checks(failed_checks: list[str]) -> str | None:
    """The cause a failed quality check points to. Earlier entries are more specific, so they win."""
    return next((name for name, cause in CAUSES.items() if set(cause.checks) & set(failed_checks)), None)
