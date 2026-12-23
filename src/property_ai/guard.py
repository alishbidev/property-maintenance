"""Decide whether a generated query may run.

The query is parsed, never pattern-matched, and only what is on a list is allowed: one
SELECT, the gold tables, known columns and known functions. What runs is the SQL written
back out from the checked parse tree, with full table names and a row limit, not the
model's original text.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from property_ai.catalog import TABLES

MAX_ROWS = 200
MAX_SQL_CHARS = 6000

# Class names of sqlglot's function nodes. Anything else, including functions it does not know, is refused.
ALLOWED_FUNCTIONS = {
    "Sum", "Count", "CountIf", "Avg", "Min", "Max", "Median", "Quantile", "Stddev", "AnyValue",
    "Round", "Abs", "Ceil", "Floor", "Greatest", "Least", "SafeDivide",
    "Coalesce", "Nullif", "If", "Case", "Cast", "TryCast", "And", "Or", "Xor",
    "Concat", "Substring", "Left", "Right", "Upper", "Lower", "Trim", "StartsWith", "Contains",
    "Year", "Month", "Quarter", "Week", "Day", "DayOfWeek", "DayOfMonth", "Extract", "LastDay",
    "AddMonths", "DateAdd", "DateSub", "DateDiff", "TsOrDsAdd", "TsOrDsToDate", "TsOrDsDiff", "TimeToStr", "DateTrunc",
    "TimestampTrunc", "TimeStrToTime", "StrToDate", "StrToTime", "Date", "MonthsBetween",
    "RowNumber", "Rank", "DenseRank", "Lag", "Lead", "FirstValue", "LastValue",
}
FORBIDDEN_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter, exp.Command,
                   exp.Into, exp.Values, exp.Placeholder, exp.Parameter, exp.SessionParameter, exp.Lateral, exp.Unnest)
# Reading single rows without saying which part they are makes one building or kind of work look like the total.
ROW_KEYS = {"gold_overdue_by_building": ({"building_id", "address"}, {"danger_class"}),
            "gold_overdue_by_category": ({"category"}, {"danger_class"}),
            "gold_overdue_by_copy": ({"copy_day"}, {"danger_class"}),
            "gold_violation_changes": ({"copy_day"}, {"danger_class"}, {"change"}),
            "gold_monthly_cost": ({"month"}, {"work_type"}, {"community_board"}),
            "gold_cost_changes": ({"month"}, {"work_type"})}


class UnsafeQuery(ValueError):
    """The query may not run. The message is safe to show and to send back to the model."""


@dataclass(frozen=True)
class CheckedQuery:
    sql: str
    tables: tuple[str, ...]
    columns: tuple[str, ...]


def _visible_ctes(node: exp.Expression) -> set[str]:
    """CTE names a table reference at ``node`` can see. A CTE sees only those defined before it."""
    names: set[str] = set()
    child, parent = node, node.parent
    inside: exp.Expression | None = child if isinstance(child, exp.CTE) else None
    while parent is not None:
        if isinstance(parent, exp.CTE):
            inside = parent
        elif isinstance(parent, exp.With):
            for cte in parent.expressions:
                if cte is inside:
                    break
                names.add(cte.alias.lower())
        elif isinstance(parent, exp.Query):
            with_ = parent.args.get("with_") or parent.args.get("with")
            if with_ is not None and with_ is not child:
                names.update(cte.alias.lower() for cte in with_.expressions)
        child, parent = parent, parent.parent
    return names


def _pinned(where: exp.Expression | None) -> set[str]:
    """Columns held to one value by the WHERE clause. IN and OR allow several, so they don't count."""
    found = set()
    for same in where.find_all(exp.EQ) if where is not None else ():
        for column, value in ((same.this, same.expression), (same.expression, same.this)):
            if (isinstance(column, exp.Column) and (not value.find(exp.Column) or value.find(exp.Select))
                    and not same.find_ancestor(exp.Or, exp.Not, exp.Case)):
                found.add(column.name.lower())
    return found


def _check_row_keys(select: exp.Select) -> None:
    """A query that reads detail rows directly must show, or hold to one value, every column that identifies a row."""
    source = select.args.get("from_") or select.args.get("from")
    if source is None or not isinstance(source.this, exp.Table) or source.this.name.lower() not in ROW_KEYS:
        return
    own = [node for part in select.expressions for node in part.walk()]
    grouped = select.args.get("group") or select.args.get("distinct") or any(
        isinstance(node, exp.AggFunc) and not node.find_ancestor(exp.Window) for node in own)
    if grouped or any(isinstance(node, exp.Star) for node in own):
        return
    mentioned = {node.name.lower() for node in own if isinstance(node, exp.Column)} | _pinned(select.args.get("where"))
    for alternatives in ROW_KEYS[source.this.name.lower()]:
        if not mentioned & alternatives:
            key = " or ".join(sorted(alternatives))
            raise UnsafeQuery(f"{source.this.name} has one row per {key}, so a single row is not the total. "
                              f"For totals use SUM with GROUP BY; otherwise include {key} in the output.")


def _check_totals(select: exp.Select) -> None:
    """Sums and counts that would count the same thing twice."""
    source = select.args.get("from_") or select.args.get("from")
    joins = select.args.get("joins") or []
    tables = [part.this for part in (source, *joins) if part is not None and isinstance(part.this, exp.Table)]
    own = {table.name.lower() for table in tables if table.name.lower() in TABLES}
    if own and joins:
        raise UnsafeQuery("Joining these tables repeats rows. Use one table, or total each one in its own subquery first.")
    group = select.args.get("group")
    fixed = _pinned(select.args.get("where")) | {c.name.lower() for c in (group.find_all(exp.Column) if group else ())}
    calls = [node for item in (*select.expressions, select.args.get("having"), select.args.get("order")) if item is not None
             for node in item.find_all(exp.Sum, exp.Avg, exp.Count) if node.find_ancestor(exp.Select) is select]
    if "gold_overdue_by_building" in own and "danger_class" not in fixed:
        for call in calls:
            if isinstance(call, exp.Count) and not isinstance(call.this, exp.Distinct):
                raise UnsafeQuery("gold_overdue_by_building has one row per building and danger class. "
                                  "To count buildings use COUNT(DISTINCT building_id).")
            if not isinstance(call, exp.Count) and "homes" in {c.name.lower() for c in call.find_all(exp.Column)}:
                raise UnsafeQuery("homes is repeated for each danger class, so it can't be added up here.")
    if "gold_overdue_by_copy" in own and "copy_day" not in fixed and any(isinstance(c, exp.Sum | exp.Avg) for c in calls):
        raise UnsafeQuery("gold_overdue_by_copy has the full total for every copy_day. Pick one copy_day or group by it.")


def check_sql(sql: str, catalog: str = "workspace", schema: str = "property", max_rows: int = MAX_ROWS) -> CheckedQuery:
    if len(sql) > MAX_SQL_CHARS:
        raise UnsafeQuery("The query is too long.")
    try:
        statements = [s for s in sqlglot.parse(sql, dialect="databricks") if s is not None]
    except sqlglot.errors.SqlglotError as error:
        raise UnsafeQuery(f"The query is not valid SQL: {str(error)[:200]}") from None
    if len(statements) != 1:
        raise UnsafeQuery("Exactly one statement is allowed.")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise UnsafeQuery("Only SELECT queries are allowed.")
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise UnsafeQuery(f"{type(node).__name__.upper()} is not allowed.")
        if isinstance(node, exp.With) and node.args.get("recursive"):
            raise UnsafeQuery("Recursive queries are not allowed.")
        if isinstance(node, exp.Func) and type(node).__name__ not in ALLOWED_FUNCTIONS:
            name = node.name if isinstance(node, exp.Anonymous) else node.sql_name()
            raise UnsafeQuery(f"The function {name} is not allowed.")

    used: set[str] = set()
    for table in list(tree.find_all(exp.Table)):
        if not isinstance(table.this, exp.Identifier):
            raise UnsafeQuery("Table functions and file paths are not allowed.")
        name, db, cat = table.name.lower(), table.db.lower(), table.catalog.lower()
        if not db and not cat and name in _visible_ctes(table):
            continue
        if name not in TABLES or db not in ("", schema) or cat not in ("", catalog):
            raise UnsafeQuery(f"The table {table.sql(dialect='databricks', comments=False)[:80]} is not available. "
                              f"Available tables: {', '.join(TABLES)}.")
        used.add(name)
        table.set("this", exp.to_identifier(name))
        table.set("db", exp.to_identifier(schema))
        table.set("catalog", exp.to_identifier(catalog))
    if not used:
        raise UnsafeQuery("The query does not read any property table.")

    columns = {column.name.lower() for column in tree.find_all(exp.Column)}
    known = {c for table in used for c in TABLES[table].columns}
    aliases = {a.alias.lower() for a in tree.find_all(exp.Alias)} | {
        c.name.lower() for t in tree.find_all(exp.TableAlias) for c in t.columns}
    unknown = columns - known - aliases - {"*"}
    if unknown:
        raise UnsafeQuery(f"Unknown column: {', '.join(sorted(unknown))}.")
    for select in tree.find_all(exp.Select):
        _check_totals(select)
        _check_row_keys(select)

    limit = tree.args.get("limit")
    size = limit.expression if isinstance(limit, exp.Limit) else None
    if size is None or not isinstance(size, exp.Literal) or not size.is_int or int(size.name) > max_rows:
        tree = tree.limit(max_rows, copy=False)
    return CheckedQuery(tree.sql(dialect="databricks", pretty=True, comments=False), tuple(sorted(used)),
                        tuple(sorted(columns & known)))
