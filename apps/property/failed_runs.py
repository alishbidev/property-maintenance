"""Explain why a Databricks job run failed."""

import streamlit as st
from shared import AUDIT_FILE, connection, connection_error, text

from property_ai.diagnose import Diagnosis, diagnose
from property_ai.evidence import from_databricks, recent_failures
from property_ai.usage import JOBS


@st.cache_data(ttl=60, show_spinner=False)
def failures():
    return [f for f in recent_failures(connection()[0], limit=100) if f.job in JOBS]


def show(result: Diagnosis) -> None:
    (st.info if result.cause == "unknown" else st.error)(f"**{result.title}**", icon=":material/troubleshoot:")
    st.markdown(text(result.explanation))
    st.markdown("**What to do**\n" + "".join(f"\n{i}. {step}" for i, step in enumerate(result.steps, 1)))
    st.markdown(f"**Your data:** {result.data_state}")
    if result.evidence:
        st.markdown("**Evidence from the logs**")
        st.code("\n".join(result.evidence), language=None, wrap_lines=True)
    how = {"quality check": "A failed quality check names this cause, so it is certain which check stopped the run.",
           "AI": "An AI chose this cause from a fixed list. Check the evidence before acting on it.",
           "none": "The AI gave no usable answer, so no cause is suggested."}[result.decided_by]
    st.caption(how)
    with st.expander("Everything collected for this run"):
        st.code("\n".join(result.all_evidence), language=None, wrap_lines=True)
        st.caption(f"Request {result.request_id} · {result.seconds:.1f} s · {result.tokens:,} tokens · {result.model}")


st.title("Failed runs")
st.caption("Explains why a Databricks job failed, with the log lines that show it. It only reads: it never reruns a job "
           "or changes data.")
try:
    with st.spinner("Looking for failed runs"):
        found = failures()
except Exception as error:  # signing in or listing jobs failed
    connection_error(error)
    st.stop()
if not found:
    st.success("None of this project's jobs failed in the last 60 days.", icon=":material/check_circle:")
    st.stop()

chosen = st.selectbox("Failed run", found, format_func=lambda f: f"{f.started} · {f.job} · {f.task}")
if st.button("Explain", type="primary"):
    with st.spinner("Reading the logs. This can take a minute while the database starts."):
        try:
            client, model, warehouse = connection()
            evidence = from_databricks(client, warehouse, chosen.run_id, chosen.task)
            st.session_state.diagnosis = (chosen, diagnose(evidence, model, AUDIT_FILE))
        except Exception as error:  # the run may have been deleted since it was listed
            st.session_state.diagnosis = None
            st.error(f"Couldn't read that run ({type(error).__name__}). Please try again.", icon=":material/error:")
if st.session_state.get("diagnosis") and st.session_state.diagnosis[0] == chosen:
    st.divider()
    show(st.session_state.diagnosis[1])
