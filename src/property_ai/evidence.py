"""Collect what a failed run left behind, as numbered lines with private details removed."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from itertools import islice

MAX_LINE = 600
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_NOISE = re.compile(r"(at [\w.$]+[.(]|at \w{1,5}$|JVM stacktrace:|An exception has occurred, use %tb)")
_PRIVATE = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
    (re.compile(r"https?://[\w.-]*databricks\.com\S*"), "<workspace-url>"),
    (re.compile(r"\[dev [^\]]+\]\s*"), ""),
    (re.compile(r"(?i)\b(?:dapi|dkea|ghp_|github_pat_|AKIA)[\w-]{8,}"), "<secret>"),
    (re.compile(r"(?i)\b(password|token|secret|api[_-]?key)(\s*[=:]\s*)\S+"), r"\1\2<secret>"),
    (re.compile(r"(?i)[a-z]:[\\/]+users[\\/]+[^\\/\s'\"]+"), "<home>"),
    (re.compile(r"/(?:home|Users)/[^/\s'\"]+"), "<home>"),
]


def redact(text: str) -> str:
    text = _ANSI.sub("", text)
    for pattern, replacement in _PRIVATE:
        text = pattern.sub(replacement, text)
    return text


@dataclass
class Evidence:
    job: str
    task: str
    lines: list[str] = field(default_factory=list)
    failed_checks: list[str] = field(default_factory=list)
    stage: str | None = None
    written: list[str] = field(default_factory=list)  # tables this run had already replaced
    has_run_record: bool = False
    earlier_tasks: list[str] = field(default_factory=list)  # tasks of the same run that had succeeded

    def add(self, label: str, text: str | None) -> None:
        for part in redact(text or "").splitlines():
            line = " ".join(part.split())[:MAX_LINE]
            if line and not _NOISE.match(line) and f"{label}: {line}" not in self.lines:
                self.lines.append(f"{label}: {line}")


def add_run_record(evidence: Evidence, record: dict) -> None:
    """Add a row of pipeline_runs: the pipeline's own account of the failure."""
    evidence.has_run_record = True
    evidence.stage = record.get("failed_stage")
    evidence.add("failed stage", evidence.stage)
    evidence.add("pipeline error", str(record.get("error") or ""))
    for line in json.loads(record.get("checks") or "[]"):
        if "status=FAIL" in line:
            evidence.failed_checks.append(line.split("check=", 1)[1].split(" ", 1)[0])
        evidence.add("quality check", line)
    counts = json.loads(record.get("row_counts") or "{}")
    evidence.written = list(counts)
    if counts:
        evidence.add("rows written", ", ".join(f"{name}={count}" for name, count in counts.items()))


@dataclass(frozen=True)
class FailedRun:
    run_id: int
    job: str
    task: str
    started: str


def recent_failures(client, limit: int = 25) -> list[FailedRun]:
    """The latest failed tasks of saved jobs, newest first."""
    found = []
    from databricks.sdk.service.jobs import RunType
    runs = client.jobs.list_runs(completed_only=True, expand_tasks=True, limit=25, run_type=RunType.JOB_RUN)
    for run in islice(runs, 100):  # one-off test runs are left out
        for task in _failed_tasks(run):
            started = _iso(task.start_time or run.start_time)
            found.append(FailedRun(run.run_id, redact(run.run_name or "job"), task.task_key,
                                   f"{started[:10]} {started[11:16]} UTC"))
        if len(found) >= limit:
            break
    return found[:limit]


def _failed_tasks(run) -> list:
    """Serverless compute retries a failed task by itself; only the last attempt of each counts."""
    latest = {t.task_key: t for t in sorted(run.tasks or [], key=lambda t: t.attempt_number or 0)}
    return [t for t in latest.values() if t.state and t.state.result_state
            and t.state.result_state.value in ("FAILED", "TIMEDOUT")]


RECORD_COLUMNS = ["run_id", "started_at", "status", "failed_stage", "error", "row_counts", "checks"]


def _schema_of(parameters: list[str]) -> str | None:
    """The schema whose run log belongs to a task, read from the task's own parameters."""
    if not parameters or parameters[0] not in ("load", "weather", "rebuild"):  # the other steps write no run log
        return None
    values = dict(zip(parameters, parameters[1:], strict=False))
    catalog = values.get("--catalog", "workspace")
    name = f"{catalog}.{values.get('--schema', 'property')}"
    return name if re.fullmatch(r"\w+\.\w+", name) else None


def _iso(milliseconds: int) -> str:
    from datetime import UTC, datetime
    return datetime.fromtimestamp(milliseconds / 1000, UTC).isoformat()


def from_databricks(client, warehouse, run_id: int, task_key: str | None = None) -> Evidence:
    """Join a failed job run with the pipeline's own run log (matched on schema and time)."""
    run = client.jobs.get_run(run_id)
    failed = [t for t in _failed_tasks(run) if task_key in (None, t.task_key)]
    if not failed:
        raise ValueError("That run has no failed task.")
    task = failed[0]
    done = [t.task_key for t in run.tasks if t.state and t.state.result_state and t.state.result_state.value == "SUCCESS"]
    evidence = Evidence(redact(run.run_name or "job"), task.task_key, earlier_tasks=done)
    parameters = list(task.python_wheel_task.parameters or []) if task.python_wheel_task else []
    evidence.add("task", f"{task.task_key} {task.state.result_state.value}")
    if parameters:
        for given in run.job_parameters or []:
            place, value = "{{job.parameters." + given.name + "}}", str(given.value or given.default or "")
            parameters = [parameter.replace(place, value) for parameter in parameters]
        evidence.add("task command", " ".join(parameters))
    output = client.jobs.get_run_output(task.run_id)
    evidence.add("task message", output.error or task.state.state_message)
    evidence.add("task trace", "\n".join(_ANSI.sub("", output.error_trace or "").strip().splitlines()[-4:]))
    schema = _schema_of(parameters)
    if schema:
        from property_ai.clients import QueryFailed
        try:
            result = warehouse.run(
                f"SELECT {', '.join(RECORD_COLUMNS)} FROM {schema}.pipeline_runs WHERE status = 'failed' "
                f"AND started_at BETWEEN '{_iso(task.start_time)}' AND '{_iso(task.end_time or task.start_time)}' "
                "ORDER BY started_at DESC LIMIT 20")
            records = [dict(zip(result.columns, row, strict=True)) for row in result.rows]
            # Two runs writing to one schema at once cannot be told apart: no record beats the wrong record.
            if len(records) == 1:
                add_run_record(evidence, records[0])
        except QueryFailed:  # no run log there: the failure came before the pipeline could write one
            pass
    if schema and not evidence.has_run_record:
        evidence.add("run log", "no entry for this run")
    return evidence
