"""One Databricks connection for all pages."""

from pathlib import Path

import streamlit as st

from property_ai.clients import DatabricksChat, DatabricksWarehouse, app_client, data_facts, has_app_login

AUDIT_FILE = Path(__file__).resolve().parents[2] / "data" / "ai_audit" / "requests.jsonl"
BLUE, RED, GREY = "#2a78d6", "#e34948", "#8a8a86"


@st.cache_resource(show_spinner=False)
def connection():
    client = app_client()
    return client, DatabricksChat(client), DatabricksWarehouse(client)


@st.cache_data(ttl=600, show_spinner=False)
def facts():
    return data_facts(connection()[2])


def text(value: str) -> str:
    """Dollar signs as they are: in pairs, Streamlit would read them as a formula."""
    return value.replace("$", r"\$")


def connection_error(error: Exception) -> None:
    login = "the app's own login" if has_app_login() else "your own Databricks login"
    st.error(f"Can't read from Databricks ({type(error).__name__}), using {login}. Reload the page. If it keeps happening, "
             "sign in again with `databricks auth login`, or see docs/APP.md.", icon=":material/error:")
