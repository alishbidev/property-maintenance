"""Work out what drove a change in monthly repair cost, and say it in plain words.

All arithmetic is in whole cents. The kinds of work add up exactly to the change; districts are another view of the same
change. If a view doesn't add up, or the total differs from the pipeline's own table, `analyse` raises instead of
returning a figure. No AI: it was tried, and some of its sentences had a wrong direction (docs/APP.md).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date

from property_ai.clients import TABLES_IN, Warehouse

DEMOLITION = "Demolition"
SMALL_SHARE = 0.05   # kinds of work that moved less than this share of the largest move are named together
HARDLY = 0.01        # a change below this share of the earlier cost is "hardly changed"


class NotReconciled(RuntimeError):
    """The parts do not add up to the total, so no explanation may be shown."""


@dataclass(frozen=True)
class Part:
    name: str
    before: int  # cents
    after: int
    orders_before: int = 0
    orders_after: int = 0

    @property
    def change(self) -> int:
        return self.after - self.before


@dataclass(frozen=True)
class Analysis:
    month: date
    total: Part
    kinds: list[Part]      # largest moves first
    districts: list[Part]

    @property
    def previous(self) -> date:
        return earlier(self.month)

    @property
    def demolition(self) -> Part | None:
        return next((k for k in self.kinds if k.name == DEMOLITION), None)


def earlier(month: date) -> date:
    return date(month.year - (month.month == 1), (month.month - 2) % 12 + 1, 1)


def changes_by_month(warehouse: Warehouse, tables: str = TABLES_IN) -> list[tuple[date, int]]:
    """Every settled month with its change in cents, newest first."""
    rows = warehouse.run(f"SELECT month, CAST(SUM(change) * 100 AS BIGINT) AS cents FROM {tables}.gold_cost_changes "
                         "GROUP BY month ORDER BY month DESC").rows
    return [(date.fromisoformat(month), cents) for month, cents in rows]


def _district(code: str) -> str:
    return f"Community board {code}" if code not in ("0", "unknown") else "District not known"


def _parts(rows: list[list], month: date, name) -> list[Part]:
    found: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for row_month, kind, district, cents, orders in rows:
        after = row_month == month.isoformat()
        part = found[name(kind, district)]
        part[after] += cents
        part[2 + after] += orders
    parts = [Part(key, *values) for key, values in found.items()]
    return sorted(parts, key=lambda p: (-abs(p.change), p.name))


def analyse(warehouse: Warehouse, month: date, tables: str = TABLES_IN) -> Analysis:
    rows = warehouse.run(f"""
SELECT month, work_type, community_board, CAST(SUM(cost) * 100 AS BIGINT) AS cents, SUM(orders) AS orders
FROM {tables}.gold_monthly_cost WHERE is_settled AND month IN (DATE'{month}', DATE'{earlier(month)}')
GROUP BY month, work_type, community_board""").rows
    published = warehouse.run(f"SELECT work_type, CAST(change * 100 AS BIGINT) AS cents FROM {tables}.gold_cost_changes "
                              f"WHERE month = DATE'{month}'").rows
    if not published:
        raise ValueError(f"There is no settled change for {month:%B %Y}.")
    total = _parts(rows, month, lambda kind, district: "All work")[0]
    kinds, districts = _parts(rows, month, lambda kind, _: kind), _parts(rows, month, lambda _, district: _district(district))
    if {k.name: k.change for k in kinds if k.change} != {name: cents for name, cents in published if cents}:
        raise NotReconciled("The kinds of work differ between the two cost tables.")
    if any(sum(p.change for p in view) != total.change for view in (kinds, districts)):
        raise NotReconciled("The parts do not add up to the change in total cost.")
    return Analysis(month, total, kinds, districts)


def dollars(cents: float) -> str:
    return f"${abs(cents) / 100:,.0f}"


def _moved(cents: int) -> str:
    return "did not change" if not cents else f"{'rose' if cents > 0 else 'fell'} by {dollars(cents)}"


def _list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _name(part: Part) -> str:
    return f"work with the code {part.name}" if part.name.isupper() else part.name.lower()  # a code we can't explain


def _each(parts: list[Part]) -> str:
    return _list([f"{_name(p)} ({dollars(p.change)})" for p in parts])


def hardly_changed(a: Analysis) -> bool:
    return abs(a.total.change) < HARDLY * max(a.total.before, 1)


def headline(a: Analysis) -> str:
    before, after = f"{dollars(a.total.before)} in {a.previous:%B %Y}", f"{dollars(a.total.after)} in {a.month:%B %Y}"
    if hardly_changed(a):
        return f"Repair cost hardly changed: {before} and {after}."
    percent = f" ({100 * abs(a.total.change) / a.total.before:.1f}%)" if a.total.before else ""
    return f"Repair cost {_moved(a.total.change)}{percent}, from {before} to {after}."


def summary(a: Analysis) -> str:
    limit = SMALL_SHARE * abs(a.kinds[0].change)
    moved = [k for k in a.kinds if k.change and abs(k.change) >= limit]
    up, down = [k for k in moved if k.change > 0], [k for k in moved if k.change < 0]
    if not moved:
        return "No kind of work changed."
    if hardly_changed(a):
        text = "The moves cancelled each other out."
        text += f" Up: {_each(up)}." if up else ""
        text += f" Down: {_each(down)}." if down else ""
    else:
        same, other = (up, down) if a.total.change > 0 else (down, up)
        text = f"The largest driver was {_name(same[0])}, which {_moved(same[0].change)}."
        text += f" Also {'up' if a.total.change > 0 else 'down'}: {_each(same[1:])}." if same[1:] else ""
        text += f" The other way: {_each(other)}." if other else ""
    if a.demolition and a.demolition.change:
        text += (f" Demolitions are rare and expensive ({a.demolition.orders_before} before, {a.demolition.orders_after} after). "
                 f"Without them, repair cost {_moved(a.total.change - a.demolition.change)}.")
    return text


def monthly_totals(warehouse: Warehouse, tables: str = TABLES_IN) -> list[list]:
    """Settled months: cost of demolitions and of all other work, in dollars."""
    return warehouse.run(f"SELECT month, is_demolition, SUM(cost) AS cost FROM {tables}.gold_monthly_cost WHERE is_settled "
                         "GROUP BY month, is_demolition ORDER BY month").rows
