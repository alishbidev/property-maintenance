"""What drove a change in monthly repair cost."""

from datetime import date

import altair as alt
import pandas as pd
import streamlit as st
from shared import BLUE, GREY, RED, connection, connection_error, facts, text

from property_ai import costs


@st.cache_data(ttl=600, show_spinner=False)
def months():
    warehouse = connection()[2]
    return costs.changes_by_month(warehouse), costs.monthly_totals(warehouse)


@st.cache_data(ttl=600, show_spinner=False)
def analysis(month):
    return costs.analyse(connection()[2], month)


def signed(cents: int) -> str:
    return f"{'+' if cents > 0 else '−' if cents < 0 else ''}{costs.dollars(cents)}"


def history(rows: list[list]) -> alt.Chart:
    kinds = ["All other work", "Demolition"]
    # Months as text: the browser would shift a date by its time zone, and show January as December.
    frame = pd.DataFrame([(f"{date.fromisoformat(m):%b %Y}", kinds[demolition in (True, "true")], cost)
                          for m, demolition, cost in rows],
                         columns=["month", "kind", "cost"])
    return alt.Chart(frame).mark_bar(stroke="white", strokeWidth=1).encode(
        x=alt.X("month:O", sort=None, title=None, axis=alt.Axis(labelAngle=-45, labelOverlap=True)),
        y=alt.Y("cost:Q", title="Cost ($)", axis=alt.Axis(format="~s", tickCount=5)),
        color=alt.Color("kind:N", title=None, scale=alt.Scale(domain=kinds, range=[BLUE, GREY]),
                        legend=alt.Legend(orient="top")),
        order=alt.Order("kind:N"),
        tooltip=[alt.Tooltip("month:O", title="Month"), alt.Tooltip("kind:N", title="Work"),
                 alt.Tooltip("cost:Q", title="Cost", format="$,.0f")]).properties(height=260)


def change_chart(parts: list[costs.Part]) -> alt.LayerChart:
    frame = pd.DataFrame([(p.name, p.change / 100, signed(p.change)) for p in parts if p.change],
                         columns=["name", "change", "label"])
    reach = max(frame["change"].abs().max(), 1) * 1.35  # room for the labels
    base = alt.Chart(frame).encode(
        y=alt.Y("name:N", sort=None, title=None, axis=alt.Axis(labelLimit=220, ticks=False, domain=False)),
        x=alt.X("change:Q", title="Change in cost ($)", scale=alt.Scale(domain=[-reach, reach]),
                axis=alt.Axis(format="~s", tickCount=5)),
        tooltip=[alt.Tooltip("name:N", title="What"), alt.Tooltip("label:N", title="Change")])
    colours = alt.condition("datum.change > 0", alt.value(RED), alt.value(BLUE))
    down = base.transform_filter("datum.change < 0").mark_text(align="right", dx=-6).encode(text="label:N")
    up = base.transform_filter("datum.change > 0").mark_text(align="left", dx=6).encode(text="label:N")
    return (base.mark_bar(size=18, cornerRadiusEnd=4).encode(color=colours) + down + up).properties(
        height=34 * len(frame) + 40)


def table(parts: list[costs.Part], what: str, a: costs.Analysis) -> None:
    before, after = f"{a.previous:%b %Y}", f"{a.month:%b %Y}"
    frame = pd.DataFrame([(p.name, p.before / 100, p.after / 100, p.change / 100, p.orders_before, p.orders_after)
                          for p in [*parts, a.total]],
                         columns=[what, before, after, "Change", f"Orders {before}", f"Orders {after}"])
    money = st.column_config.NumberColumn(format="dollar")
    st.dataframe(frame, hide_index=True, width="stretch", column_config={before: money, after: money, "Change": money})


st.title("Cost changes")
st.caption("Repairs that the city ordered from contractors in the Bronx because the owner didn't make them: completed orders, "
           "in the month they were ordered. Calculated by code, no AI.")
try:
    with st.spinner("Reading the tables. This can take a minute while the database starts."):
        found, totals = months()
        newest = facts()
except Exception as error:  # signing in or the first query failed
    connection_error(error)
    st.stop()
if not found:
    st.info("There are no settled months to compare yet.", icon=":material/info:")
    st.stop()

st.altair_chart(history(totals), width="stretch")
st.info(f"Months after {newest.last_settled:%B %Y} are left out. Many of their orders are still being completed, so their cost "
        "looks too low.", icon=":material/hourglass_top:")

choices = {f"{month:%B %Y}: {signed(cents)}": month for month, cents in found}
month = choices[st.selectbox("Month, compared with the month before", list(choices))]
try:
    with st.spinner("Calculating"):
        a = analysis(month)
except costs.NotReconciled:
    st.error("The parts don't add up to the total change, so nothing is shown. The daily job may be replacing the tables; "
             "try again in a few minutes.", icon=":material/error:")
    st.stop()
except Exception as error:
    connection_error(error)
    st.stop()
st.subheader(text(costs.headline(a)))
st.markdown(text(costs.summary(a)))
kinds, districts = st.tabs(["By kind of work", "By district"])
for tab, parts, what in ((kinds, a.kinds, "Kind of work"), (districts, a.districts, "District")):
    with tab:
        if any(p.change for p in parts):
            st.altair_chart(change_chart(parts), width="stretch")
        table(parts, what, a)
        st.caption("These add up exactly to the change. The records show what changed, not why.")
