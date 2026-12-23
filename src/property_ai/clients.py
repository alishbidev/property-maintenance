"""Databricks access: the chat model and the SQL warehouse. Signs in with your CLI profile; no keys in the repo."""

from __future__ import annotations

import configparser
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Protocol

from property_ai.catalog import DataFacts

DEFAULT_MODEL = os.environ.get("PROPERTY_AI_MODEL", "databricks-qwen3-next-80b-a3b-instruct")
APP_PROFILE = os.environ.get("PROPERTY_APP_PROFILE", "property-app")
QUERY_TIMEOUT_SECONDS = 45
TABLES_IN = f"workspace.{os.environ.get('PROPERTY_SCHEMA', 'property')}"
MODEL_CALL_SPACING_SECONDS = 1.0  # Free Edition allows only a few model calls per second


class ModelUnavailable(RuntimeError):
    """The model is over its rate limit or did not reply in time."""


class QueryFailed(RuntimeError):
    """The warehouse rejected or cancelled the query."""


@dataclass
class ModelReply:
    text: str
    tokens: int = 0


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]
    statement_id: str | None = None
    types: list[str] = field(default_factory=list)


class ChatModel(Protocol):
    name: str

    def complete(self, messages: list[dict[str, str]]) -> ModelReply: ...


class Warehouse(Protocol):
    def run(self, sql: str) -> QueryResult: ...


def workspace_client(profile: str | None = None):
    """Your own login, or the one saved under `profile`."""
    from databricks.sdk import WorkspaceClient
    from databricks.sdk.core import Config
    chosen = {"profile": profile} if profile else {}
    return WorkspaceClient(config=Config(http_timeout_seconds=20, retry_timeout_seconds=60, **chosen))


def has_app_login() -> bool:
    """Is there a separate read-only login on this computer? (see app_login.py)"""
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(os.environ.get("DATABRICKS_CONFIG_FILE") or Path.home() / ".databrickscfg", encoding="utf-8")
    return parser.has_section(APP_PROFILE)


def app_client():
    """The app's read-only login if it was set up, otherwise your own. The page says which one is used."""
    return workspace_client(APP_PROFILE if has_app_login() else None)


class DatabricksChat:
    def __init__(self, client, name: str = DEFAULT_MODEL):
        self.client, self.name = client, name
        self._lock, self._next_call = threading.Lock(), 0.0

    def _call(self, body: dict) -> dict:
        """One call at a time, spaced out, so concurrent questions queue instead of tripping the rate limit."""
        from databricks.sdk.errors import DeadlineExceeded, TooManyRequests
        with self._lock:
            time.sleep(max(0.0, self._next_call - time.monotonic()))
            try:
                return self.client.api_client.do("POST", f"/serving-endpoints/{self.name}/invocations", body=body)
            except (TimeoutError, TooManyRequests, DeadlineExceeded) as error:
                raise ModelUnavailable(str(error)) from error
            finally:
                self._next_call = time.monotonic() + MODEL_CALL_SPACING_SECONDS

    def complete(self, messages: list[dict[str, str]]) -> ModelReply:
        body = {"messages": messages, "max_tokens": 2000, "temperature": 0}
        reply = self._call(body)
        content = reply["choices"][0]["message"].get("content") or ""
        if isinstance(content, list):  # reasoning models return parts; keep only the answer text
            content = "".join(part.get("text", "") for part in content if part.get("type") == "text")
        return ModelReply(content, (reply.get("usage") or {}).get("total_tokens", 0))


_NUMERIC = {"DECIMAL": float, "DOUBLE": float, "FLOAT": float, "INT": int, "LONG": int, "SHORT": int, "BYTE": int}


def last_loaded(warehouse: Warehouse, tables: str = TABLES_IN) -> str | None:
    """When the pipeline last finished (UTC). A fixed query, separate from what the model may ask."""
    result = warehouse.run(f"SELECT MAX(finished_at) FROM {tables}.pipeline_runs WHERE status = 'succeeded'")
    value = result.rows[0][0] if result.rows else None
    return f"{value[:10]} {value[11:16]} UTC" if value else None


def data_facts(warehouse: Warehouse, tables: str = TABLES_IN) -> DataFacts:
    row = warehouse.run(f"""
SELECT (SELECT MAX(copy_day) FROM {tables}.loaded_copies), (SELECT COUNT(*) FROM {tables}.loaded_copies),
       MIN(month), MAX(CASE WHEN is_settled THEN month END), MAX(month) FROM {tables}.gold_monthly_cost""").rows[0]
    day, *months = (date.fromisoformat(value) for value in (row[0], *row[2:]))
    return DataFacts(day, row[1], *months)


class DatabricksWarehouse:
    def __init__(self, client, warehouse_id: str | None = None):
        self.client = client
        self.warehouse_id = warehouse_id or os.environ.get("PROPERTY_WAREHOUSE_ID") or next(client.warehouses.list()).id

    def run(self, sql: str) -> QueryResult:
        from databricks.sdk.service.sql import StatementState
        api = self.client.statement_execution
        response = api.execute_statement(statement=sql, warehouse_id=self.warehouse_id, wait_timeout="10s",
                                         row_limit=1000)
        deadline = time.monotonic() + QUERY_TIMEOUT_SECONDS
        while response.status.state in (StatementState.PENDING, StatementState.RUNNING):
            if time.monotonic() > deadline:
                api.cancel_execution(response.statement_id)
                raise QueryFailed(f"The query took longer than {timedelta(seconds=QUERY_TIMEOUT_SECONDS)} "
                                  "and was cancelled.")
            time.sleep(1)
            response = api.get_statement(response.statement_id)
        if response.status.state != StatementState.SUCCEEDED:
            message = response.status.error.message if response.status.error else response.status.state.value
            raise QueryFailed(message[:400])
        columns = response.manifest.schema.columns or []
        types = [column.type_name.value for column in columns]
        rows = [[_NUMERIC.get(kind, str)(value) if value is not None else None
                 for kind, value in zip(types, row, strict=True)]
                for row in (response.result.data_array or [])]
        return QueryResult([column.name for column in columns], rows, response.statement_id, types)
