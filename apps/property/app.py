"""The property maintenance app.

    streamlit run apps/property/app.py
"""

import streamlit as st

st.navigation([st.Page("ask.py", title="Ask your data", icon=":material/query_stats:", default=True),
               st.Page("late_repairs.py", title="Late repairs", icon=":material/schedule:"),
               st.Page("cost_changes.py", title="Cost changes", icon=":material/payments:"),
               st.Page("failed_runs.py", title="Failed runs", icon=":material/troubleshoot:"),
               st.Page("usage_cost.py", title="Usage and cost", icon=":material/monitoring:"),
               st.Page("documents.py", title="Project documents", icon=":material/menu_book:")]).run()
