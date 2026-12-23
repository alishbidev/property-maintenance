"""The downloader against a pretend city site. No internet needed."""

import gzip
import re

import pytest

from property_platform import download as d
from property_platform.sources import SOURCES, Source

DAY = "2026-01-10"
SOURCE = Source("violations", "x", "violationid", ("violationid", "note"), "boroid = 2", "inspectiondate")


class City:
    def __init__(self, ids, extra=0, fail_after=None):
        self.ids, self.extra, self.fail_after, self.calls = sorted(ids), extra, fail_after, 0

    def __call__(self, dataset, query):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise OSError("connection lost")
        if query["select"] == "count(*)":
            return f'"count"\n"{len(self.ids) + self.extra}"\n'
        after = re.search(r"violationid > (\d+)", query["where"])
        left = [i for i in self.ids if not after or i > int(after[1])][:int(query["limit"])]
        return "violationid,note\n" + "".join(f'{i},"a, b"\n' for i in left)


@pytest.fixture(autouse=True)
def one_source(monkeypatch):
    monkeypatch.setitem(SOURCES, "violations", SOURCE)
    monkeypatch.setattr(d.download, "__defaults__", (d.fetch, 3))


def take(root, city):
    return d.snapshot(DAY, root, city, {"violations": SOURCE})


def test_every_row_is_saved_once(tmp_path):
    found = take(tmp_path, City(range(9, 17)))["sources"]["violations"]
    assert found["rows"] == 8 and len(found["files"]) == 3
    assert d.check(DAY, tmp_path) == [] and d.latest(tmp_path) == DAY


def test_continues_after_a_lost_connection(tmp_path):
    with pytest.raises(OSError):
        take(tmp_path, City(range(8), fail_after=2))
    with pytest.raises(FileNotFoundError):
        d.latest(tmp_path)
    city = City(range(8))
    assert take(tmp_path, city)["sources"]["violations"]["rows"] == 8
    assert city.calls == 3  # the last page, the empty one, and the count
    assert d.check(DAY, tmp_path) == []


def test_a_copy_with_missing_rows_is_not_closed(tmp_path):
    with pytest.raises(ValueError, match="Row counts differ"):
        take(tmp_path, City(range(8), extra=1))
    assert not (tmp_path / DAY / "manifest.json").exists()


def test_a_finished_copy_is_never_changed(tmp_path):
    take(tmp_path, City(range(3)))
    with pytest.raises(FileExistsError):
        take(tmp_path, City(range(9)))


def test_changed_missing_and_extra_files_are_reported(tmp_path):
    take(tmp_path, City(range(8)))
    folder = tmp_path / DAY / "violations"
    (folder / "part-0001.csv.gz").write_bytes(gzip.compress(b"violationid,note\n1,x\n"))
    (folder / "part-0002.csv.gz").unlink()
    (folder / "part-0009.csv.gz").write_bytes(b"")
    problems = "\n".join(d.check(DAY, tmp_path))
    assert "part-0001.csv.gz: changed" in problems and "part-0002.csv.gz: missing" in problems
    assert "part-0009.csv.gz: not in the list" in problems


def test_new_column_names_stop_the_download(tmp_path):
    with pytest.raises(ValueError, match="columns are not the expected ones"):
        take(tmp_path, lambda dataset, query: "id,other\n1,2\n")


def test_private_fields_are_not_requested():
    for source in SOURCES.values():
        assert not {"apartment", "novdescription", "omodescription", "hwodescription", "status_description",
                    "complaint_anonymous_flag"} & set(source.columns)
        assert source.key in source.columns


def test_the_unfinished_day_is_left_out():
    assert SOURCE.where(DAY) == "boroid = 2 AND inspectiondate >= '2024-01-01' AND inspectiondate < '2026-01-10'"
    assert SOURCES["buildings"].where(DAY) == "boroid = 2"
