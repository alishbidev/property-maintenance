"""What is overdue, how dangerous it is, and what falls due next."""

import altair as alt
import pandas as pd
import streamlit as st
from shared import BLUE, connection, connection_error

from property_ai import late

COLUMNS = ["Address", "District", "Homes", "Overdue", "Owner reported a repair", "Due in 30 days", "Oldest due date"]


@st.cache_data(ttl=600, show_spinner=False)
def overview():
    return late.overview(connection()[2])


@st.cache_data(ttl=600, show_spinner=False)
def details(level: str):
    warehouse = connection()[2]
    return (late.worst_buildings(warehouse, level), late.due_next(warehouse, level), late.by_category(warehouse, level))


def bars(rows: list[list]) -> alt.LayerChart:
    frame = pd.DataFrame([(r[0].capitalize(), r[1]) for r in rows], columns=["name", "overdue"])
    base = alt.Chart(frame).encode(
        y=alt.Y("name:N", sort=None, title=None, axis=alt.Axis(labelLimit=280, ticks=False)),
        x=alt.X("overdue:Q", title="Overdue violations", scale=alt.Scale(domain=[0, 1.1 * frame["overdue"].max()]),
                axis=alt.Axis(format=",.0f", tickCount=5)),
        tooltip=[alt.Tooltip("name:N", title="Kind of repair"), alt.Tooltip("overdue:Q", title="Overdue", format=",")])
    return (base.mark_bar(color=BLUE, size=18, cornerRadiusEnd=4)
            + base.mark_text(align="left", dx=6).encode(text=alt.Text("overdue:Q", format=","))
            ).properties(height=34 * len(rows) + 40)


def show_over_time(found: late.Overview) -> None:
    st.subheader("Over time")
    days = sorted({day for day, _, _ in found.trend})
    if len(days) < 2:
        st.info(f"The history starts on {days[0]}. It grows by a day each evening, once the daily job has run.",
                icon=":material/history:")
        return
    frame = pd.DataFrame(found.trend, columns=["day", "level", "overdue"])
    # Real dates, not text: the browser would read text as another time zone's midnight, and show the day before.
    frame = frame[frame.level != "I"].assign(level=frame.level.map(late.LEVELS), day=pd.to_datetime(frame.day))
    st.caption("Overdue violations, one chart per danger level, each with its own scale.")
    for column, level in zip(st.columns(3), ("Immediately hazardous", "Hazardous", "Not hazardous"), strict=True):
        part = frame[frame.level == level]
        column.altair_chart(alt.Chart(part, title=level).mark_line(color=BLUE, strokeWidth=2, point=True).encode(
            x=alt.X("day:T", title=None, axis=alt.Axis(format="%d %b", tickCount=4)),
            y=alt.Y("overdue:Q", title=None, scale=alt.Scale(zero=False), axis=alt.Axis(format=",.0f", tickCount=4)),
            tooltip=[alt.Tooltip("day:T", title="Day", format="%d %B %Y"), alt.Tooltip("overdue:Q", format=",")],
        ).properties(height=200), width="stretch")
    last = days[-1]
    st.markdown(f"**What changed by {last}**")
    changed = [(kind.capitalize(), n) for day, kind, n in found.changes if day == last]
    if changed:
        st.dataframe(pd.DataFrame(changed, columns=["What happened", "Violations"]), hide_index=True, width="stretch",
                     column_config={"Violations": st.column_config.NumberColumn(format="%,d")})
        st.caption("One violation can count more than once, for example when it is both postponed and reported as repaired.")
    else:
        st.markdown("Nothing changed since the day before.")


st.title("Late repairs")
st.caption("Repairs that the city ordered owners in the Bronx to make. Fixed rules, no AI and no prediction.")
try:
    with st.spinner("Reading the tables. This can take a minute while the database starts."):
        found = overview()
except late.NotReconciled:
    st.error("The overdue totals differ between two tables, so nothing is shown. The daily job may be replacing them; try "
             "again in a few minutes.", icon=":material/error:")
    st.stop()
except Exception as error:  # signing in or the first query failed
    connection_error(error)
    st.stop()

st.markdown(f"##### {found.total('overdue'):,} violations are overdue in {found.buildings:,} buildings on {found.day}")
st.caption("Overdue means open in the city's records, with a due date that has passed. Some were probably repaired without "
           "the city being told.")
table = pd.DataFrame([(f"{x.danger_class} · {x.name}", x.overdue, x.owner_reported, x.due_soon, x.buildings)
                      for x in found.levels],
                     columns=["Danger level", "Overdue", "Of those, owner reported a repair", "Due in 30 days",
                              "Buildings with overdue"])
st.dataframe(table, hide_index=True, width="stretch", column_config={
    c: st.column_config.NumberColumn(format="%,d") for c in table.columns[1:]})
st.caption(f"For {found.total('owner_reported'):,} of them the owner reported a repair, but the city hasn't closed the "
           "violation. The report may be late, refused or not checked yet.")

show_over_time(found)

st.subheader("Look closer")
level = st.segmented_control("Danger level", ["C", "B", "A"], default="C", required=True,
                             format_func=lambda x: f"{x} · {late.LEVELS[x]}")
try:
    with st.spinner("Reading the details"):
        worst, soon, categories = details(level)
except Exception as error:
    connection_error(error)
    st.stop()
st.markdown("**Kinds of repair**")
st.altair_chart(bars(categories), width="stretch")
most, due = st.tabs(["Most overdue buildings", "Most due in the next 30 days"])
with most:
    st.dataframe(pd.DataFrame(worst, columns=COLUMNS), hide_index=True, width="stretch")
with due:
    if soon:
        st.dataframe(pd.DataFrame(soon, columns=["Address", "District", "Homes", "Due in 30 days", "Already overdue"]),
                     hide_index=True, width="stretch")
    else:
        st.markdown("Nothing at this danger level falls due in the next 30 days.")
st.caption(f"The first {late.TOP} buildings, for this danger level only. District is the community board in the Bronx.")
