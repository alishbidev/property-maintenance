import json
from types import SimpleNamespace as NS

import pytest

from property_ai.clients import ModelReply, ModelUnavailable, QueryResult
from property_ai.diagnose import data_state, diagnose
from property_ai.evaluate_diagnosis import load_cases
from property_ai.evidence import RECORD_COLUMNS, Evidence, from_databricks, recent_failures, redact
from property_ai.runbook import CAUSES, cause_for_checks


class FakeModel:
    name = "fake"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, messages):
        self.seen.append(messages[-1]["content"])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(reply, 10)


def says(cause, lines=(1,), explanation="The website did not answer."):
    return json.dumps({"cause": cause, "evidence": list(lines), "explanation": explanation})


def evidence(*lines, **changes):
    return Evidence("job", "task", list(lines), **changes)


def test_every_quality_check_that_stops_a_load_has_exactly_one_cause(spark, settings, save_copy, monkeypatch):
    """A new check in the pipeline must be given a cause in the runbook."""
    from small_copy import weather_text

    from property_platform import pipeline, quality, weather
    ran = []
    monkeypatch.setattr(quality, "enforce", ran.extend)
    save_copy("2026-01-10")
    pipeline.load(spark, settings, "2026-01-10")
    weather.snapshot("2026-01-10", settings.weather_dir, lambda _: weather_text({"2024-01-01": (0, 4)}))
    weather.load(spark, settings, "2026-01-10")
    listed = [check for cause in CAUSES.values() for check in cause.checks]
    assert {check.name for check in ran if check.severity == "error"} == set(listed) and len(listed) == len(set(listed))
    assert cause_for_checks(["orders_amount_negative", "problems_status_unknown"]) == "city_new_code"


def test_failed_check_decides_the_cause_even_if_the_model_disagrees():
    fail = "quality check: check=orders_amount_negative status=FAIL observed=1 expected=0"
    result = diagnose(evidence("task: x", fail, failed_checks=["orders_amount_negative"], has_run_record=True),
                      FakeModel(says("platform_error")))
    assert (result.cause, result.decided_by, result.evidence) == ("city_bad_values", "quality check", [fail])
    assert result.steps == list(CAUSES["city_bad_values"].steps)


def test_model_must_choose_a_known_cause_and_point_to_real_lines():
    model = FakeModel(says("solar_flare"), says("city_unreachable", [1, 99]))
    result = diagnose(evidence("pipeline error: URLError"), model)
    assert result.cause == "city_unreachable" and result.evidence == ["pipeline error: URLError"]
    assert "not one of the causes" in model.seen[1]
    uncited = says("city_unreachable", [])
    assert diagnose(evidence("a"), FakeModel(uncited, uncited)).cause == "unknown"


def test_falls_back_to_unknown_when_there_is_no_answer():
    result = diagnose(evidence("task message: SystemExit: 1"), FakeModel(ModelUnavailable("busy")))
    assert (result.cause, result.decided_by) == ("unknown", "none") and "Not known" in result.data_state
    assert diagnose(evidence(), FakeModel()).cause == "unknown"


def test_invented_number_is_dropped_from_the_explanation():
    result = diagnose(evidence("rows=3"), FakeModel(says("download_incomplete", explanation="About 5000 rows are missing.")))
    assert "5000" not in result.explanation


def test_data_state_says_what_was_already_updated():
    assert "last good run" in data_state(evidence(has_run_record=True))
    written = ["silver_problems", "silver_buildings"]
    assert "silver_problems, silver_buildings" in data_state(evidence(has_run_record=True, written=written))
    later = data_state(evidence(has_run_record=True, earlier_tasks=["download"]))
    assert "download" in later and "Everything still holds" not in later
    assert data_state(Evidence("job", "download")) == "This step doesn't change the tables."


@pytest.mark.parametrize(("text", "gone"), [
    ("owner ann.lee@example.com", "ann.lee"), ("https://dbc-1-2.cloud.databricks.com/?o=9#job/1", "dbc-1"),
    ("[dev ann_lee] property-daily", "ann_lee"), (r"C:\Users\ann\data", "ann"), ("/Workspace/Users/ann/x", "ann"),
    ("token=abc123", "abc123"), ("key dapi0123456789abcdef", "dapi0123")])
def test_private_details_are_removed(text, gone):
    assert gone not in redact(text)


def _run(parameters, tasks=1):
    state = NS(result_state=NS(value="FAILED"), state_message="Workload failed")
    return NS(run_name="property-daily", job_parameters=[NS(name="schema", value="property_test", default="property")], tasks=[
        NS(task_key="load", attempt_number=n, state=state, run_id=n, start_time=1797887158320, end_time=1797887189045,
           python_wheel_task=NS(parameters=parameters)) for n in range(tasks)])


def _collect(records, parameters=("load", "--schema", "{{job.parameters.schema}}")):
    jobs = NS(get_run=lambda _: _run(list(parameters), 2),
              get_run_output=lambda _: NS(error="SystemExit: 1", error_trace="\x1b[31mat com.x.Y(Z.scala:1)\x1b[0m"))
    ran = []

    class Warehouse:
        def run(self, sql):
            ran.append(sql)
            return QueryResult(RECORD_COLUMNS, [[r.get(c) for c in RECORD_COLUMNS] for r in records])
    return from_databricks(NS(jobs=jobs), Warehouse(), 1), ran


def test_job_run_is_joined_with_the_right_run_record():
    record = {"failed_stage": "clean", "error": "boom", "row_counts": "{}", "checks": "[]"}
    found, ran = _collect([record])
    assert found.stage == "clean" and "pipeline error: boom" in found.lines
    assert "FROM workspace.property_test.pipeline_runs" in ran[0]              # the schema this run was given
    assert not any("Z.scala" in line for line in found.lines)
    unclear, _ = _collect([record, record])                                    # cannot tell which: use neither
    assert not unclear.has_run_record and "run log: no entry for this run" in unclear.lines
    assert _collect([record], ("download", "--schema", "property"))[1] == []   # this step writes no run log


def test_retries_are_listed_once():
    client = NS(jobs=NS(list_runs=lambda **_: [NS(**vars(_run([], 2)), run_id=7, start_time=1797887158320)]))
    assert [(f.run_id, f.task, f.started) for f in recent_failures(client)] == [(7, "load", "2026-12-21 21:05 UTC")]


def test_schema_name_from_job_parameters_cannot_inject_sql():
    _, ran = _collect([], ("load", "--schema", "x; DROP TABLE y"))
    assert ran == []


def test_saved_failures_are_well_formed():
    cases = load_cases()
    assert len({c["id"] for c in cases}) == len(cases) and {c["cause"] for c in cases} <= set(CAUSES)
    for case in cases:
        Evidence(**case["evidence"])
