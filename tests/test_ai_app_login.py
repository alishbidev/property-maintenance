"""The app's own login: saving its key safely, and a check that cannot pass by accident."""

from pathlib import Path

import pytest

from property_ai import app_login, clients
from property_ai.app_login import MUST_FAIL, READABLE, check, has_profile, save_profile
from property_ai.clients import QueryFailed, QueryResult

ROOT = Path(__file__).resolve().parents[1]
KEY = {"host": "https://example.test", "client_id": "id", "client_secret": "not-a-real-key"}


class Warehouse:
    def __init__(self, change_error="PERMISSION_DENIED: no MODIFY", read_error=None):
        self.change_error, self.read_error = change_error, read_error

    def run(self, sql):
        error = self.change_error if sql in MUST_FAIL.values() else self.read_error
        if error:
            raise QueryFailed(error)
        return QueryResult(["1"], [[1]])


@pytest.mark.parametrize("before", ["", "[DEFAULT]\nhost = https://mine.test\nauth_type = databricks-cli",
                                    "; my note\n[DEFAULT]\nhost = https://mine.test\n\n[__settings__]\nx = 1\n"])
def test_saving_the_key_keeps_the_rest_of_the_file(tmp_path, before):
    path = tmp_path / "cfg"
    path.write_text(before, encoding="utf-8")
    save_profile(path, "property-app", KEY)
    text = path.read_text(encoding="utf-8")
    assert text.startswith(before)
    assert has_profile(path, "DEFAULT") is ("[DEFAULT]" in before)
    assert has_profile(path, "property-app") and "client_secret = not-a-real-key\n" in text


def test_an_existing_key_is_never_overwritten(tmp_path):
    path = tmp_path / "cfg"
    save_profile(path, "property-app", KEY)
    before = path.read_text(encoding="utf-8")
    with pytest.raises(SystemExit, match="already in"):
        save_profile(path, "property-app", KEY | {"client_secret": "another"})
    assert path.read_text(encoding="utf-8") == before


def test_the_key_is_saved_but_never_printed(tmp_path, monkeypatch, capsys):
    from types import SimpleNamespace as Fake
    monkeypatch.setenv("DATABRICKS_CONFIG_FILE", str(tmp_path / "cfg"))
    login = Fake(id="1", application_id="id")
    client = Fake(config=Fake(host=KEY["host"]), service_principals=Fake(list=lambda filter: [login]),
                  service_principal_secrets_proxy=Fake(create=lambda who, lifetime: Fake(secret="not-a-real-key")))
    app_login.create_key(client)
    assert "not-a-real-key" not in capsys.readouterr().out
    assert "not-a-real-key" in (tmp_path / "cfg").read_text(encoding="utf-8")


@pytest.mark.parametrize(("warehouse", "passes"), [
    (Warehouse(), True),
    (Warehouse(change_error=None), False),                    # a change was allowed
    (Warehouse(change_error="TABLE_OR_VIEW_NOT_FOUND"), False),  # refused for another reason: proves nothing
    (Warehouse(read_error="PERMISSION_DENIED"), False),       # a page would not work
])
def test_check_passes_only_when_reads_work_and_changes_are_refused(warehouse, passes):
    assert check(warehouse) is passes


def test_the_check_cannot_change_data_even_if_permissions_are_wrong():
    for sql in MUST_FAIL.values():
        assert sql.startswith(("SELECT", "CREATE TABLE")) or sql.endswith("WHERE false")


def test_the_app_prefers_its_own_login(monkeypatch, tmp_path):
    for page in (ROOT / "apps").rglob("*.py"):
        assert "workspace_client" not in page.read_text(encoding="utf-8"), page
    asked, path = [], tmp_path / "cfg"
    monkeypatch.setenv("DATABRICKS_CONFIG_FILE", str(path))
    monkeypatch.setattr(clients, "workspace_client", asked.append)
    clients.app_client()
    save_profile(path, clients.APP_PROFILE, KEY)
    clients.app_client()
    assert asked == [None, "property-app"]  # your own login only while there is no separate one


def test_single_records_are_not_readable():
    assert not {t for tables in READABLE.values() for t in tables if t.startswith(("silver", "history"))}
