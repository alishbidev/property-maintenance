"""What the workspace uses in Databricks, where it could use less, and what a month might cost on a paid account."""

import json
from collections import defaultdict
from datetime import UTC, datetime

import altair as alt
import pandas as pd
import streamlit as st
from shared import AUDIT_FILE, BLUE

from property_ai import usage

COMMAND = r".venv\Scripts\python -m property_ai.usage refresh"


def dollars(value: float) -> str:
    return "under $0.01" if 0 < value < 0.01 else f"${value:,.2f}"


def bars(rows: list[tuple[str, float]], *, across: bool) -> alt.LayerChart:
    """One bar per name, with its amount. `across` puts the names down the side."""
    frame = pd.DataFrame([(name, cost, dollars(cost)) for name, cost in rows], columns=["name", "cost", "label"])
    names = alt.Axis(title=None, labelLimit=200, labelAngle=0)
    amounts = alt.Axis(title="At list prices ($)", format=",.2f", tickCount=5)
    tips = [alt.Tooltip("name:N", title="What" if across else "Day"), alt.Tooltip("label:N", title="Cost")]
    chart = alt.Chart(frame)
    if across:
        base = chart.encode(y=alt.Y("name:N", sort=None, axis=names), x=alt.X("cost:Q", axis=amounts), tooltip=tips)
        text = base.mark_text(align="left", dx=6)
        shape = {"cornerRadiusEnd": 4, "height": 18}
    else:
        base = chart.encode(x=alt.X("name:N", sort=None, axis=names), y=alt.Y("cost:Q", axis=amounts), tooltip=tips)
        text = base.mark_text(dy=-8)
        shape = {"cornerRadiusEnd": 4, "width": {"band": 0.7} if len(rows) > 10 else 36}
    layers = [base.mark_bar(color=BLUE, **shape)]
    if across or len(rows) <= 10:  # with many days the labels would collide; the tooltip still shows them
        layers.append(text.encode(text="label:N"))
    return alt.layer(*layers).properties(height=max(90, 34 * len(rows) + 40) if across else 260)


def totals(summary: dict, key: str) -> dict[str, float]:
    found: dict[str, float] = defaultdict(float)
    for row in summary["costs"]:
        found[row[key]] += row["cost"]
    return found


def show_suggestions(summary: dict) -> None:
    st.subheader("Where to save")
    found = usage.suggestions(summary)
    if not found:
        st.markdown("Nothing worth changing in these records.")
    for item in found:
        with st.container(border=True):
            st.markdown(f"**{item['title']}**")
            st.markdown(f"{item['why']} Worth about {dollars(item['saving'])} so far.".replace("$", r"\$"))
            st.caption(f"Keep in mind: {item['catch']}")
            st.caption(item["how"])
    if found:
        st.caption("These are fixed rules, not AI, and the savings can overlap. This page changes no settings.")


def show_estimate(summary: dict, asked: list[dict]) -> None:
    st.subheader("What a month might cost")
    st.caption("For a paid account, using the prices and speeds recorded here. Change the numbers to match your plans.")
    requests, tokens = sum(p["requests"] for p in asked), sum(p["tokens"] for p in asked)
    one, two, three = st.columns(3)
    days = one.number_input("Days used per month", 1, 31, 22)
    visits = two.number_input("Visits per day", 0, 200, 4, help="A visit is a stretch of work that wakes the database.")
    minutes = three.number_input("Minutes per visit", 1, 480, 10)
    questions = one.number_input("AI questions per visit", 0, 500, 5)
    loads = two.number_input("Daily loads per day", 0, 24, 1)
    stop = three.number_input("Database stops after (minutes)", 1, 120,
                              int(summary["database"]["stop_after_minutes"]) if summary["database"] else 10)
    prices = summary["model_price_per_million_tokens"]
    model = usage.main_model(summary)
    per_question = round(tokens / requests) if requests and tokens else 1500
    rows = usage.monthly_estimate(summary, days=days, visits=visits, minutes=minutes, questions=questions, loads=loads,
                                  tokens_per_question=per_question, stop_after=stop, model=model)
    known = [r["cost"] for r in rows if r["cost"] is not None]
    st.metric("Estimated month" if len(known) == len(rows) else "Estimated month, incomplete", dollars(sum(known)))
    st.table(pd.DataFrame([(r["item"], r["basis"], "Not enough records" if r["cost"] is None else dollars(r["cost"]))
                           for r in rows], columns=["Item", "Based on", "Cost"]).set_index("Item"))
    notes = [f"{per_question:,} tokens per question ({'the average in this app' if requests and tokens else 'assumed'})"]
    if model:
        notes.append(f"{model} at {dollars(prices[model])} per million tokens")
    if summary["database"]:
        notes.append(f"the database at {dollars(summary['database']['cost_per_hour'])} per hour, size "
                     f"{summary['database']['size'].replace('_', '-')}")
    st.caption(f"Assumes {', '.join(notes)}, and visits that don't overlap. A rough guide, not a quote: tax and discounts "
               "are left out, and more data makes loads and questions slower.".replace("$", r"\$"))


def show_details(summary: dict, asked: list[dict]) -> None:
    with st.expander("Job runs"):
        runs = [(r["day"], r["job"], {"SUCCEEDED": "Worked", None: "Unknown"}.get(r["result"], "Failed"),
                 f"{r['minutes']:.1f}" if r["minutes"] else "-", dollars(r["cost"])) for r in reversed(summary["job_runs"])]
        st.dataframe(pd.DataFrame(runs, columns=["Day", "Job", "Result", "Minutes", "Cost"]), hide_index=True)
    with st.expander("AI requests"):
        models: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
        for row in summary["ai"]:
            for i, name in enumerate(("requests", "tokens", "refused")):
                models[row["model"]][i] += row[name]
        table = [(m, f"{r:,}", f"{t:,}", f"{x:,}") for m, (r, t, x) in sorted(models.items(), key=lambda i: -i[1][1])]
        st.table(pd.DataFrame(table, columns=["Model", "Requests", "Tokens", "Refused, too busy"]).set_index("Model"))
        st.caption("All requests in the workspace, including tests, and also days that are not billed yet.")
        if asked:
            st.table(pd.DataFrame([(p["page"], f"{p['requests']:,}", f"{p['tokens']:,}") for p in asked],
                                  columns=["Page of this app", "Requests", "Tokens"]).set_index("Page of this app"))
            st.caption("From this app's own log on this computer.")


st.title("Usage and cost")
st.caption("What the whole workspace used in Databricks, other projects included, valued at Databricks' "
           "list prices. **On the free account you pay nothing.** Counted from billing records, no AI.")
if not usage.SUMMARY_FILE.exists():
    st.info("There is no usage summary yet. Run this in the project folder, then reload the page. It uses your own "
            "Databricks login, because the app's login can't read billing records.", icon=":material/info:")
    st.code(COMMAND, language="powershell")
    st.stop()
try:
    summary = json.loads(usage.SUMMARY_FILE.read_text(encoding="utf-8"))
    by_area, by_day = totals(summary, "area"), totals(summary, "day")
    old = usage.is_old(summary, datetime.now(UTC).date())
except (OSError, ValueError, KeyError, TypeError):
    st.error("The usage summary can't be read. Run this to make a new one, then reload the page.", icon=":material/error:")
    st.code(COMMAND, language="powershell")
    st.stop()
if not by_day:
    st.info("Databricks has no billing records for this period yet.", icon=":material/info:")
    st.stop()

if old:
    st.warning("This summary is more than two days old. To update it, run the command at the bottom of the page.",
               icon=":material/schedule:")
if summary["unpriced_records"]:
    st.warning(f"{summary['unpriced_records']:,} records have no list price, so the total is too low.",
               icon=":material/warning:")
asked = usage.pages(AUDIT_FILE)
total = sum(by_area.values())
top = max(by_area, key=by_area.get)
left, middle, right = st.columns(3)
left.metric("Value so far", dollars(total))
middle.metric(f"Biggest part: {top.lower() if top != 'AI model' else top}",
              f"{100 * by_area[top] / total:.0f}%" if total else "-")
right.metric("Days with usage", len(by_day))
st.caption(f"{min(by_day)} to {max(by_day)}. Bills arrive some hours late: these run until "
           f"{summary['billed_until'][:16]} UTC, so the last day may be incomplete.")

own = sum(row["cost"] for row in summary["costs"] if row["area"] == "Jobs" and row["name"] in usage.JOBS)
st.caption(f"This project's own jobs made up {dollars(own)} of it. The rest can't be split by project.".replace("$", r"\$")
           if own else "None of this project's own jobs have been billed yet.")

st.subheader("What it goes on")
st.altair_chart(bars(sorted(by_area.items(), key=lambda i: -i[1]), across=True), width="stretch")
st.subheader("Day by day")
st.altair_chart(bars(sorted(by_day.items()), across=False), width="stretch")
found = usage.jumps(summary["costs"])
if found is None:
    st.caption(f"Sudden jumps are reported once there are more than {usage.MIN_DAYS_FOR_JUMPS} days of records.")
elif found:
    st.markdown("\n".join(f"- **{j['day']}** cost {dollars(j['cost'])}, against {dollars(j['normal'])} on a normal day."
                          for j in reversed(found)).replace("$", r"\$"))
else:
    st.caption("No sudden jumps.")
show_suggestions(summary)
show_estimate(summary, asked)
st.subheader("Details")
show_details(summary, asked)
st.caption(f"Summary made {summary['refreshed_at'][:16].replace('T', ' ')} UTC. To update it, run:")
st.code(COMMAND, language="powershell")
