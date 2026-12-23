import json
from datetime import date

import pytest

from property_ai.catalog import DataFacts
from property_ai.clients import ModelReply, ModelUnavailable, QueryFailed, QueryResult
from property_ai.engine import PropertyAssistant, system_prompt, unsupported_numbers
from property_ai.evaluate import CASES, matches

FACTS = DataFacts(date(2026, 12, 23), 1, date(2024, 1, 1), date(2026, 6, 1), date(2026, 12, 1))
GOOD_SQL = "SELECT SUM(cost) AS cost FROM gold_monthly_cost WHERE month = DATE'2026-03-01'"
MARCH = QueryResult(["cost"], [[575376.32]], "stmt-1")


def plan(sql=GOOD_SQL):
    return json.dumps({"status": "sql", "sql": sql, "interpretation": "Cost of completed orders in March 2026"})


class FakeModel:
    name = "fake"

    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def complete(self, messages):
        self.seen.append([dict(m) for m in messages])
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return ModelReply(reply, 10)


class FakeWarehouse:
    def __init__(self, *results):
        self.results, self.ran = list(results), []

    def run(self, sql):
        self.ran.append(sql)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def ask(question, model, warehouse=None, **options):
    return PropertyAssistant(model, warehouse or FakeWarehouse(), FACTS, **options).ask(question)


def test_answer_carries_its_evidence():
    warehouse = FakeWarehouse(MARCH)
    answer = ask("Cost in March 2026?", FakeModel(plan(), "Completed orders cost $575,376 in March 2026."), warehouse)
    assert (answer.status, answer.summary_checked, answer.warnings) == ("answered", True, [])
    assert answer.sql == warehouse.ran[0]
    assert answer.sources == ["workspace.property.gold_monthly_cost"]
    assert any(d.startswith("Cost:") for d in answer.definitions)


def test_invented_number_is_replaced_by_the_real_result():
    answer = ask("Cost?", FakeModel(plan(), "It cost $600,000, up 12%."), FakeWarehouse(MARCH))
    assert answer.status == "answered" and not answer.summary_checked
    assert "575,376.32" in answer.text and "12%" not in answer.text


def test_blocked_query_never_reaches_the_warehouse_and_is_audited(tmp_path):
    bad, warehouse, audit = plan("SELECT * FROM silver_violations"), FakeWarehouse(), tmp_path / "audit" / "requests.jsonl"
    answer = ask("Show raw rows", FakeModel(bad, bad), warehouse, audit_file=audit)
    assert answer.status == "blocked" and warehouse.ran == []
    record = json.loads(audit.read_text(encoding="utf-8"))
    assert record["status"] == "blocked" and "silver_violations" in record["message"]


def test_failed_query_gets_one_correction():
    model = FakeModel(plan("SELECT nope FROM gold_monthly_cost"), plan(), "It cost $575,376.32.")
    answer = ask("Cost?", model, FakeWarehouse(MARCH))
    assert answer.status == "answered" and answer.attempts == 2
    assert "Unknown column: nope" in model.seen[1][-1]["content"]
    assert ask("Cost?", FakeModel(plan(), plan()), FakeWarehouse(QueryFailed("x"), QueryFailed("x"))).status == "error"


def test_refusals_and_clear_states():
    for status in ("clarify", "unsupported"):
        answer = ask("Is it good?", FakeModel(json.dumps({"status": status, "message": "Which figure?"})))
        assert (answer.status, answer.text) == (status, "Which figure?")
    assert "busy" in ask("Cost?", FakeModel(ModelUnavailable("limit"))).text
    assert ask(" ", FakeModel()).status == "clarify"
    assert ask("x" * 501, FakeModel()).status == "unsupported"
    assert ask("Cost?", FakeModel(plan()), FakeWarehouse(QueryResult(["cost"], [[None]]))).status == "no_data"


@pytest.mark.parametrize(("where", "warned"), [
    ("month = DATE'2026-06-01'", False), ("month = DATE'2026-07-01'", True), ("year(month) = 2025", False),
    ("year(month) = 2026", True), ("is_settled AND year(month) = 2026", False), ("NOT is_settled", True),
    ("month >= DATE'2025-01-01'", True), ("month >= DATE'2025-01-01' AND month < DATE'2026-01-01'", False),
    ("month BETWEEN DATE'2026-01-01' AND DATE'2026-06-01'", False), ("work_type = 'Heating'", True)])
def test_months_that_are_not_settled_are_flagged(where, warned):
    answer = ask("Cost?", FakeModel(plan(f"SELECT SUM(cost) AS cost FROM gold_monthly_cost WHERE {where}"), "$575,376."),
                 FakeWarehouse(MARCH))
    assert any("not settled" in w for w in answer.warnings) is warned


def test_the_prompt_states_what_the_tables_cover_now():
    text = system_prompt(FACTS)
    assert "2026-12-23" in text and "June 2026" in text and "can't be answered yet" in text


def test_number_check():
    assert unsupported_numbers("$575,376 or about $575 thousand in March 2026", "In March 2026?", MARCH) == []
    assert unsupported_numbers("up 12%", "In March 2026?", MARCH) == ["12"]


def test_scoring_rules():
    assert matches([["C", 10.0]], [["C", 1, 10.004]], "rows")
    assert not matches([["C", 10.0]], [["C", 10.0], ["B", 9.0]], "rows")      # extra rows are wrong
    assert matches([[1.0], [2.0]], [[2.0, 1.0]], "values")
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    assert len({c["id"] for c in cases}) == len(cases)
    assert all(("reference_sql" in c) == (c["expect"] == "answered") for c in cases)
