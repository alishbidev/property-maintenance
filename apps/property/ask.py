"""Ask your data: questions in plain English over the gold tables."""

import re

import altair as alt
import pandas as pd
import streamlit as st
from shared import AUDIT_FILE, BLUE, connection, connection_error, facts, text

from property_ai.charts import choose_chart, label
from property_ai.clients import last_loaded
from property_ai.engine import MAX_QUESTION_CHARS, Answer, PropertyAssistant

EXAMPLES = ["Which 5 buildings have the most overdue immediately hazardous violations?",
            "Which kinds of repair have the most overdue violations?",
            "How did monthly repair cost develop in 2025, without demolitions?"]


def is_money(column: str, frame: pd.DataFrame) -> bool:
    return pd.api.types.is_numeric_dtype(frame[column]) and any(word in column for word in ("cost", "change"))


@st.cache_data(ttl=600, show_spinner=False)
def refreshed() -> str:
    try:
        return last_loaded(connection()[2]) or "unknown"
    except Exception:  # a missing run log must not hide the answer
        return "unknown"


def show_chart(frame: pd.DataFrame) -> None:
    choice = choose_chart(frame)
    if choice is None:
        return
    value = alt.X if choice.kind == "bar" else alt.Y
    measure = value(f"{choice.value}:Q", title=label(choice.value) + (" ($)" if is_money(choice.value, frame) else ""))
    tips = [alt.Tooltip(f"{choice.label}:N", title=label(choice.label)),
            alt.Tooltip(f"{choice.value}:Q", title=label(choice.value), format=",.2f")]
    if choice.kind == "bar":
        chart = alt.Chart(frame).mark_bar(cornerRadiusEnd=4).encode(
            color=alt.value(BLUE),
            y=alt.Y(f"{choice.label}:N", sort=None, title=None, axis=alt.Axis(labelLimit=260)), x=measure, tooltip=tips)
    else:
        chart = alt.Chart(frame).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=50)).encode(
            color=alt.value(BLUE),
            x=alt.X(f"{choice.label}:O", sort=None, title=None, axis=alt.Axis(labelAngle=0, labelOverlap=True)),
            y=measure, tooltip=tips)
    st.altair_chart(chart, width="stretch")


def show_answer(answer: Answer) -> None:
    words = text(answer.text)
    if answer.status == "answered":
        st.markdown(f"##### {words}")
    elif answer.status in ("clarify", "no_data"):
        st.info(words, icon=":material/help:")
    elif answer.status in ("unsupported", "blocked"):
        st.warning(f"I can't answer that. {words}", icon=":material/block:")
    else:
        st.error(words, icon=":material/error:")
    for warning in answer.warnings:
        st.warning(warning, icon=":material/warning:")
    if not answer.rows or answer.status != "answered":
        return

    frame = pd.DataFrame(answer.rows, columns=answer.columns)
    if "month" in frame.columns and frame["month"].map(lambda m: bool(re.fullmatch(r"\d{4}-\d\d-01", str(m)))).all():
        frame["month"] = pd.to_datetime(frame["month"]).dt.strftime("%b %Y")
    show_chart(frame)
    st.dataframe(frame, hide_index=True, width="stretch", column_config={
        c: st.column_config.NumberColumn(label(c), format="$%,.2f") if is_money(c, frame) else st.column_config.Column(label(c))
        for c in frame.columns})
    st.caption(f"**How I read your question:** {answer.interpretation}")
    covered = facts()
    with st.expander("Where this comes from"):
        for definition in answer.definitions:
            st.markdown(f"- {definition}")
        st.markdown(f"**Tables:** {', '.join(f'`{s}`' for s in answer.sources)}  \n"
                    f"**Data covers:** the Bronx, records up to {covered.copy_day}  \n"
                    f"**Tables last loaded:** {refreshed()}  \n"
                    f"**Request:** `{answer.request_id}` · {answer.seconds:.1f} s · {answer.tokens:,} tokens · "
                    f"`{answer.model}`")
        if not answer.summary_checked:
            st.markdown("The AI's sentence didn't match the figures, so a plain summary is shown instead.")
    with st.expander("SQL that was run"):
        st.code(answer.sql, language="sql")


st.title("Ask your data")
st.caption("Repairs ordered in the Bronx, New York City, and what the city paid for them. An AI writes the query; it is "
           "checked and read-only. Check the definition and SQL before relying on an answer.")

if "question" not in st.session_state:
    st.session_state.question = ""
for example in EXAMPLES:
    if st.button(example, type="tertiary"):
        st.session_state.question, st.session_state.submitted = example, True
with st.form("ask", border=False):
    st.text_input("Your question", key="question", max_chars=MAX_QUESTION_CHARS,
                  placeholder="For example: What did plumbing cost in 2025?")
    if st.form_submit_button("Ask", type="primary"):
        st.session_state.submitted = True

if st.session_state.pop("submitted", False):
    with st.spinner("Working on it. The first question can take a minute while the database starts."):
        try:
            _, model, warehouse = connection()
            helper = PropertyAssistant(model, warehouse, facts(), audit_file=AUDIT_FILE)
            st.session_state.answer = helper.ask(st.session_state.question)
        except Exception as error:  # signing in or finding the warehouse failed
            st.session_state.answer = None
            connection_error(error)
if st.session_state.get("answer"):
    st.divider()
    show_answer(st.session_state.answer)
