import pytest

from property_ai.catalog import DEFINITIONS, TABLES, WORK_TYPES, categories
from property_ai.guard import UnsafeQuery, check_sql

ALLOWED = [
    "SELECT SUM(overdue) FROM gold_overdue_by_building",
    "SELECT SUM(overdue) FROM workspace.property.gold_overdue_by_building",
    "SELECT building_id, address, overdue FROM gold_overdue_by_building WHERE danger_class = 'C' ORDER BY overdue DESC LIMIT 5",
    "SELECT COUNT(DISTINCT building_id) FROM gold_overdue_by_building WHERE overdue > 0",
    "SELECT COUNT(*) FROM gold_overdue_by_building WHERE danger_class = 'C' AND overdue > 0",
    "SELECT SUM(homes) FROM gold_overdue_by_building WHERE danger_class = 'C'",
    "SELECT copy_day, SUM(overdue) FROM gold_overdue_by_copy GROUP BY copy_day",
    "SELECT SUM(open) FROM gold_overdue_by_copy WHERE copy_day = (SELECT MAX(copy_day) FROM gold_overdue_by_copy)",
    "SELECT ROUND(SUM(cost) / NULLIF(SUM(orders), 0), 2) AS average FROM gold_monthly_cost WHERE year(month) = 2025",
    "WITH m AS (SELECT month, SUM(cost) AS c FROM gold_monthly_cost GROUP BY month) SELECT a.month, a.c - b.c AS d "
    "FROM m a JOIN m b ON b.month = add_months(a.month, -1)",
    "SELECT month, work_type, change FROM gold_cost_changes ORDER BY change DESC LIMIT 1",
]
BLOCKED = {
    "DELETE FROM gold_monthly_cost": "Only SELECT",
    "DROP TABLE gold_monthly_cost": "Only SELECT",
    "UPDATE gold_monthly_cost SET orders = 0": "Only SELECT",
    "GRANT SELECT ON TABLE gold_monthly_cost TO `x`": "Only SELECT",
    "SHOW TABLES": "Only SELECT",
    "SELECT 1 FROM gold_monthly_cost; DROP TABLE gold_monthly_cost": "Exactly one",
    "SELECT * FROM silver_violations": "not available",
    "SELECT * FROM retail.gold_monthly_cost": "not available",
    "SELECT * FROM system.information_schema.tables": "not available",
    "SELECT SUM(cost) FROM gold_monthly_cost WHERE work_type IN (SELECT category FROM silver_violations)": "not available",
    "WITH silver_violations AS (SELECT * FROM silver_violations) SELECT * FROM silver_violations": "not available",
    "SELECT * FROM read_files('/Volumes/workspace/property/raw/')": "not allowed",
    "SELECT ai_query('model', work_type) FROM gold_monthly_cost": "ai_query is not allowed",
    "SELECT current_user() FROM gold_monthly_cost": "not allowed",
    "SELECT 5 AS overdue": "does not read",
    "SELECT owner FROM gold_overdue_by_building": "Unknown column",
    "SELECT COUNT(*) FROM gold_overdue_by_building WHERE overdue > 0": "COUNT.DISTINCT",
    "SELECT COUNT(building_id) FROM gold_overdue_by_building": "COUNT.DISTINCT",
    "SELECT SUM(homes) FROM gold_overdue_by_building": "repeated for each danger class",
    "SELECT SUM(overdue) FROM gold_overdue_by_copy": "every copy_day",
    "SELECT SUM(b.overdue) FROM gold_overdue_by_building b JOIN gold_monthly_cost c ON b.community_board = c.community_board":
        "repeats rows",
    "SELECT SUM(b.overdue) FROM gold_overdue_by_building b, gold_overdue_by_category c": "repeats rows",
    "SELECT building_id, overdue FROM gold_overdue_by_building ORDER BY overdue DESC LIMIT 5": "not the total",
    # The danger class must be shown or held to one value: "IN" mixes several rows of one category.
    "SELECT category, overdue FROM gold_overdue_by_category WHERE danger_class IN ('B', 'C') ORDER BY 2 DESC": "not the total",
    "SELECT category, overdue FROM gold_overdue_by_category WHERE danger_class = 'B' OR danger_class = 'C'": "not the total",
    "SELECT COUNT(*) FROM gold_overdue_by_building WHERE danger_class IN ('B', 'C')": "COUNT.DISTINCT",
    "SELECT month, cost FROM gold_monthly_cost ORDER BY cost DESC LIMIT 1": "not the total",
    "this is not sql": "Only SELECT|not valid SQL",
}


@pytest.mark.parametrize("sql", ALLOWED)
def test_allowed_queries_pass_with_full_names_and_a_row_limit(sql):
    checked = check_sql(sql)
    assert "LIMIT" in checked.sql
    assert all(f"workspace.property.{table}" in checked.sql for table in checked.tables)
    assert check_sql(checked.sql).sql == checked.sql     # the rewritten query is itself acceptable and stable


@pytest.mark.parametrize("sql", BLOCKED)
def test_unsafe_or_misleading_queries_are_blocked(sql):
    with pytest.raises(UnsafeQuery, match=BLOCKED[sql]):
        check_sql(sql)


@pytest.mark.parametrize(("limit", "expected"), [("LIMIT 5", "LIMIT 5"), ("LIMIT 99999", "LIMIT 200"), ("", "LIMIT 200")])
def test_row_limit_is_capped(limit, expected):
    sql = check_sql(f"SELECT copy_day, danger_class, open FROM gold_overdue_by_copy {limit}").sql
    assert sql.replace("\n", " ").endswith(expected)


def test_the_catalog_matches_the_pipeline():
    from property_platform import clean, config
    assert set(TABLES) == {config.OVERDUE_BY_BUILDING, config.OVERDUE_BY_CATEGORY, config.OVERDUE_BY_COPY,
                           config.VIOLATION_CHANGES, config.MONTHLY_COST, config.COST_CHANGES}
    assert set(WORK_TYPES) == {*clean.WORK_TYPES.values(), "STOPAG"}
    assert set(DEFINITIONS) <= {c for t in TABLES.values() for c in t.columns}
    assert "HEAT AND HOT WATER" in categories()
