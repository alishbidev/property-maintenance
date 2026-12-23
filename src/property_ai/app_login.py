"""The web app's own Databricks login, which can read what the pages need and change none of it.

    python -m property_ai.app_login setup      create the login and its read permissions (safe to repeat)
    python -m property_ai.app_login key        create its key and save it in your Databricks settings file
    python -m property_ai.app_login check      prove what it can and cannot do
    python -m property_ai.app_login remove     delete the login; its key stops working

All but `check` use your own login. The key is never printed.
"""

from __future__ import annotations

import argparse
import configparser
import os
from pathlib import Path

from property_ai.catalog import TABLES
from property_ai.clients import APP_PROFILE, DatabricksWarehouse, QueryFailed, app_client, workspace_client

LOGIN_NAME = "property-app"
CATALOG = "workspace"
JOBS = ("property-daily", "property-rebuild")
KEY_DAYS = 365
# Databricks refuses the SQL warehouse without the first, and the AI model and job logs without the second.
# Neither opens any table: that takes the grants in setup().
ENTITLEMENTS = ("databricks-sql-access", "workspace-access")
# The result tables, the days that are loaded, and the run log. Not the single records.
READABLE = {"property": [*TABLES, "loaded_copies", "pipeline_runs"]}


def settings_file() -> Path:
    return Path(os.environ.get("DATABRICKS_CONFIG_FILE") or Path.home() / ".databrickscfg")


def has_profile(path: Path, profile: str) -> bool:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding="utf-8")
    return bool(parser.defaults()) if profile == "DEFAULT" else parser.has_section(profile)


def save_profile(path: Path, profile: str, values: dict[str, str]) -> None:
    """Add one profile at the end; everything already in the file stays as it is."""
    if has_profile(path, profile):
        raise SystemExit(f"The profile [{profile}] is already in {path}. Delete that section first to replace the key.")
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    gap = "" if not old else "\n" if old.endswith("\n") else "\n\n"
    block = "\n".join([f"[{profile}]", *(f"{name} = {value}" for name, value in values.items())])
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(f"{gap}{block}\n")


def find_login(client):
    return next(iter(client.service_principals.list(filter=f'displayName eq "{LOGIN_NAME}"')), None)


def app_jobs(client) -> list:
    """The deployed jobs; a development deployment puts "[dev name] " in front of the job name."""
    return [job for job in client.jobs.list() if job.settings.name.split("] ")[-1] in JOBS]


def setup(client) -> None:
    from databricks.sdk.service.catalog import PermissionsChange, Privilege
    from databricks.sdk.service.iam import Patch, PatchOp, PatchSchema
    from databricks.sdk.service.jobs import JobAccessControlRequest, JobPermissionLevel
    login = find_login(client)
    print("login exists" if login else "creating the login")
    login = login or client.service_principals.create(display_name=LOGIN_NAME, active=True)
    who = login.application_id
    missing = [e for e in ENTITLEMENTS if e not in {have.value for have in login.entitlements or []}]
    if missing:
        client.service_principals.patch(login.id, schemas=[PatchSchema.URN_IETF_PARAMS_SCIM_API_MESSAGES_2_0_PATCH_OP],
                                        operations=[Patch(op=PatchOp.ADD, path="entitlements",
                                                          value=[{"value": name} for name in missing])])
        print(f"allowed {', '.join(missing)}")

    def allow(kind: str, name: str, privilege: Privilege) -> None:
        client.grants.update(kind, name, changes=[PermissionsChange(principal=who, add=[privilege])])
        print(f"allowed {privilege.value} on {name}")

    allow("catalog", CATALOG, Privilege.USE_CATALOG)
    for schema, tables in READABLE.items():
        allow("schema", f"{CATALOG}.{schema}", Privilege.USE_SCHEMA)
        for table in tables:
            allow("table", f"{CATALOG}.{schema}.{table}", Privilege.SELECT)
    for job in app_jobs(client):
        client.jobs.update_permissions(str(job.job_id), access_control_list=[
            JobAccessControlRequest(service_principal_name=who, permission_level=JobPermissionLevel.CAN_VIEW)])
        print(f"allowed CAN_VIEW on job {job.settings.name.split('] ')[-1]}")


def create_key(client) -> None:
    path = settings_file()
    if has_profile(path, APP_PROFILE):
        raise SystemExit(f"The profile [{APP_PROFILE}] is already in {path}. Delete that section first to replace the key.")
    login = find_login(client)
    if not login:
        raise SystemExit("Run setup first.")
    made = client.service_principal_secrets_proxy.create(login.id, lifetime=f"{KEY_DAYS * 86400}s")
    save_profile(path, APP_PROFILE, {"host": client.config.host, "client_id": login.application_id,
                                     "client_secret": made.secret})
    print(f"Key saved in {path} as [{APP_PROFILE}]. It works for {KEY_DAYS} days.")


# None of the changes below would alter any data, even if they were wrongly allowed.
MUST_FAIL = {
    "delete rows": "DELETE FROM workspace.property.gold_cost_changes WHERE false",
    "change rows": "UPDATE workspace.property.gold_cost_changes SET cost = cost WHERE false",
    "add rows": "INSERT INTO workspace.property.gold_cost_changes SELECT * FROM workspace.property.gold_cost_changes WHERE false",
    "change the run log": "DELETE FROM workspace.property.pipeline_runs WHERE false",
    "add a table": "CREATE TABLE workspace.property.app_login_check (x INT)",
    "read single violations": "SELECT 1 FROM workspace.property.silver_violations LIMIT 1",
    "read the history": "SELECT 1 FROM workspace.property.history_violations LIMIT 1",
}


def check(warehouse) -> bool:
    good = True
    for schema, tables in READABLE.items():
        for table in tables:
            try:
                warehouse.run(f"SELECT 1 FROM {CATALOG}.{schema}.{table} LIMIT 1")
                print(f"OK    can read {schema}.{table}")
            except QueryFailed as error:
                good = False
                print(f"WRONG cannot read {schema}.{table}: {error}")
    for action, sql in MUST_FAIL.items():
        try:
            warehouse.run(sql)
            good = False
            print(f"WRONG was allowed to {action}")
        except QueryFailed as error:
            denied = "PERMISSION" in str(error).upper()  # any other error proves nothing
            good &= denied
            reason = " ".join(str(error).split())[:110]
            print(f"{'OK    refused to' if denied else 'WRONG unclear result for'} {action}: {reason}")
    return good


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["setup", "key", "check", "remove"])
    action = parser.parse_args().action
    if action == "check":
        return 0 if check(DatabricksWarehouse(app_client())) else 1
    client = workspace_client()
    if action == "setup":
        setup(client)
    elif action == "key":
        create_key(client)
    elif login := find_login(client):
        client.service_principals.delete(login.id)
        print(f"Login deleted. You can now delete the [{APP_PROFILE}] section from {settings_file()}.")
    else:
        print("There is no such login.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
