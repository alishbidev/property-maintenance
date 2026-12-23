"""The figures of the Late repairs page. Fixed rules and fixed queries; no AI and no prediction."""

from __future__ import annotations

from dataclasses import dataclass, field

from property_ai.clients import TABLES_IN, Warehouse

LEVELS = {"C": "Immediately hazardous", "B": "Hazardous", "A": "Not hazardous", "I": "Information only"}
TOP = 25


class NotReconciled(RuntimeError):
    """The result tables disagree, for example while the daily job is replacing them."""


@dataclass(frozen=True)
class Level:
    danger_class: str
    overdue: int
    owner_reported: int
    due_soon: int
    buildings: int

    @property
    def name(self) -> str:
        return LEVELS.get(self.danger_class, self.danger_class)


@dataclass(frozen=True)
class Overview:
    day: str
    buildings: int                    # with at least one overdue violation
    levels: list[Level]
    trend: list[tuple[str, str, int]] = field(default_factory=list)    # day, danger class, overdue
    changes: list[tuple[str, str, int]] = field(default_factory=list)  # day, what happened, violations

    def total(self, figure: str) -> int:
        return sum(getattr(level, figure) for level in self.levels)


def overview(warehouse: Warehouse, tables: str = TABLES_IN) -> Overview:
    rows = warehouse.run(f"""
SELECT copy_day, danger_class, SUM(overdue) AS overdue, SUM(overdue_owner_reported) AS reported, SUM(due_soon) AS soon,
       COUNT_IF(overdue > 0) AS buildings FROM {tables}.gold_overdue_by_building GROUP BY copy_day, danger_class""").rows
    if not rows:
        raise NotReconciled("There are no overdue violations in the tables.")
    trend = [tuple(r) for r in warehouse.run(
        f"SELECT copy_day, danger_class, overdue FROM {tables}.gold_overdue_by_copy ORDER BY copy_day, danger_class").rows]
    day = rows[0][0]
    levels = sorted((Level(*r[1:]) for r in rows), key=lambda x: list(LEVELS).index(x.danger_class))
    newest = {level: overdue for at, level, overdue in trend if at == day and overdue}
    if {x.danger_class: x.overdue for x in levels if x.overdue} != newest:
        raise NotReconciled("The overdue totals differ between two tables.")
    buildings = warehouse.run(f"SELECT COUNT(DISTINCT building_id) FROM {tables}.gold_overdue_by_building "
                              "WHERE overdue > 0").rows[0][0]
    changes = [tuple(r) for r in warehouse.run(
        f"SELECT copy_day, change, SUM(violations) AS violations FROM {tables}.gold_violation_changes "
        "GROUP BY copy_day, change ORDER BY copy_day DESC, violations DESC LIMIT 200").rows]
    return Overview(day, buildings, levels, trend, changes)


def _level(danger_class: str) -> str:
    if danger_class not in LEVELS:
        raise ValueError(f"There is no danger class {danger_class!r}.")
    return danger_class


def worst_buildings(warehouse: Warehouse, danger_class: str, tables: str = TABLES_IN) -> list[list]:
    """Address, district, homes, overdue, of those owner-reported, due soon, oldest due date."""
    return warehouse.run(f"""
SELECT COALESCE(address, CONCAT('Building ', building_id)) AS address, community_board, homes, overdue, overdue_owner_reported,
       due_soon, oldest_due_date FROM {tables}.gold_overdue_by_building
WHERE danger_class = '{_level(danger_class)}' AND overdue > 0 ORDER BY overdue DESC, building_id LIMIT {TOP}""").rows


def due_next(warehouse: Warehouse, danger_class: str, tables: str = TABLES_IN) -> list[list]:
    """The buildings where most falls due next."""
    return warehouse.run(f"""
SELECT COALESCE(address, CONCAT('Building ', building_id)) AS address, community_board, homes, due_soon, overdue
FROM {tables}.gold_overdue_by_building
WHERE danger_class = '{_level(danger_class)}' AND due_soon > 0 ORDER BY due_soon DESC, building_id LIMIT {TOP}""").rows


def by_category(warehouse: Warehouse, danger_class: str, tables: str = TABLES_IN) -> list[list]:
    return warehouse.run(f"""
SELECT category, overdue, overdue_owner_reported, due_soon FROM {tables}.gold_overdue_by_category
WHERE danger_class = '{_level(danger_class)}' AND overdue > 0 ORDER BY overdue DESC, category LIMIT 10""").rows
