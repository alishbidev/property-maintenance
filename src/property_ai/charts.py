"""Choose a chart for a result, or none when a table or a single number says it better."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

TIME_COLUMNS = ("month", "copy_day")
MAX_BARS = 20


@dataclass(frozen=True)
class ChartChoice:
    kind: str  # "line" or "bar"
    label: str
    value: str


def label(column: str) -> str:
    if column == "month":
        return "Month"
    text = column.removesuffix("_pct").replace("_", " ").capitalize()
    return f"{text} (%)" if column.endswith("_pct") else text


def choose_chart(frame: pd.DataFrame) -> ChartChoice | None:
    numbers = [c for c in frame.columns if pd.api.types.is_numeric_dtype(frame[c])]
    texts = [c for c in frame.columns if c not in numbers]
    if len(frame) < 3 or len(numbers) != 1:  # several measures would need several scales
        return None
    time = [c for c in texts if c in TIME_COLUMNS]
    if len(texts) == 1 and time and frame[time[0]].is_unique:
        return ChartChoice("line", time[0], numbers[0])
    name = "address" if "address" in texts else (texts[0] if len(texts) == 1 else None)
    if name and not time and frame[name].is_unique and len(frame) <= MAX_BARS:
        return ChartChoice("bar", name, numbers[0])
    return None
