"""Download a fixed copy of the city data, and prove that it is complete and unchanged.

    python -m property_platform.download get      # downloads today's copy, or continues one that was interrupted
    python -m property_platform.download check    # compares the saved files with the copy's own list

Reads the city's public site only, without a login. A finished copy is never changed.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from property_platform.sources import SITE, SOURCES, Source

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"
PAGE = 50_000
TRIES = 5

Fetch = Callable[[str, dict[str, str]], str]


def fetch(dataset: str, query: dict[str, str]) -> str:
    return fetch_url(f"{SITE}/resource/{dataset}.csv?" + urllib.parse.urlencode({f"${k}": v for k, v in query.items()}))


def fetch_url(url: str) -> str:
    """One request, as text. Waits and tries again when the site is busy or the connection drops."""
    request = urllib.request.Request(url, headers={"User-Agent": "property-maintenance", "Accept-Encoding": "gzip"})
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                body = response.read()
                if response.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body.decode("utf-8")
        except urllib.error.HTTPError as error:
            if error.code < 500 and error.code != 429:  # our own mistake: trying again won't help
                raise
            problem: Exception = error
        except (OSError, EOFError) as error:
            problem = error
        if attempt == TRIES:
            raise problem
        time.sleep(2 ** attempt)
    raise AssertionError("unreachable")


def read_rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def count(source: Source, before: str, get: Fetch) -> int:
    return int(read_rows(get(source.dataset, {"select": "count(*)", "where": source.where(before)}))[1][0])


def _parts(folder: Path) -> list[Path]:
    return sorted(folder.glob("part-*.csv.gz"))


def _read(path: Path) -> list[list[str]]:
    with gzip.open(path, "rt", encoding="utf-8", newline="") as file:
        return list(csv.reader(file))


def _write(path: Path, text: str) -> None:
    """Written under another name first, so an interrupted write is never taken for a finished file."""
    waiting = path.with_suffix(".tmp")
    waiting.write_bytes(gzip.compress(text.encode("utf-8"), mtime=0))
    waiting.replace(path)


def download(source: Source, folder: Path, before: str, get: Fetch = fetch, page: int = PAGE) -> int:
    """Read the source page by page, each starting after the last number of the one before. Returns the row count."""
    folder.mkdir(parents=True, exist_ok=True)
    rows, last, parts = 0, None, _parts(folder)
    at = source.columns.index(source.key)
    for part in parts:  # what an earlier try already saved
        saved = _read(part)[1:]
        rows, last = rows + len(saved), saved[-1][at]
    number = len(parts)
    while True:
        where = source.where(before) + (f" AND {source.key} > {last}" if last is not None else "")
        text = get(source.dataset, {"select": ",".join(source.columns), "where": where, "order": source.key,
                                    "limit": str(page)})
        found = read_rows(text)
        if tuple(found[0]) != source.columns:
            raise ValueError(f"{source.name}: the city's columns are not the expected ones: {found[0]}")
        if len(found) == 1:
            return rows
        number += 1
        _write(folder / f"part-{number:04}.csv.gz", text)
        rows, last = rows + len(found) - 1, found[-1][at]


def snapshot(day: str, root: Path = RAW, get: Fetch = fetch, sources: dict[str, Source] = SOURCES) -> dict:
    """Download every source, compare the counts with the city's, and write the list that closes the copy."""
    folder = root / as_date(day).isoformat()
    if (folder / "manifest.json").exists():
        raise FileExistsError(f"The copy of {day} is finished. It is never changed.")

    def one(source: Source) -> dict:
        rows = download(source, folder / source.name, day, get)
        expected = count(source, day, get)
        print(f"{source.name}: {rows:,} rows, the city has {expected:,}", flush=True)
        return {"dataset": source.dataset, "where": source.where(day), "columns": list(source.columns), "rows": rows,
                "rows_at_the_city": expected,
                "files": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in _parts(folder / source.name)}}
    with ThreadPoolExecutor(3) as pool:  # a few at a time, to go easy on the city's site
        found = dict(zip(sources, pool.map(one, sources.values()), strict=True))
    wrong = [name for name, s in found.items() if s["rows"] != s["rows_at_the_city"]]
    if wrong:
        raise ValueError(f"Row counts differ for: {', '.join(wrong)}. The copy was not closed.")
    manifest = {"day": day, "finished_at": datetime.now(UTC).isoformat(timespec="seconds"), "site": SITE, "sources": found}
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return manifest


def check(day: str, root: Path = RAW) -> list[str]:
    """Every difference between the saved files and the copy's list."""
    folder, problems = root / day, []
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, source in manifest["sources"].items():
        at, seen, rows = source["columns"].index(SOURCES[name].key), set(), 0
        here = {p.name for p in _parts(folder / name)}
        problems += [f"{name}/{f}: not in the list" for f in sorted(here - set(source["files"]))]
        for file, expected in source["files"].items():
            path = folder / name / file
            if not path.exists():
                problems.append(f"{name}/{file}: missing")
                continue
            if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                problems.append(f"{name}/{file}: changed")
                continue
            found = _read(path)[1:]
            rows += len(found)
            seen.update(row[at] for row in found)
        if rows != source["rows"]:
            problems.append(f"{name}: {rows:,} rows, expected {source['rows']:,}")
        if len(seen) != rows:
            problems.append(f"{name}: {rows - len(seen):,} repeated numbers")
    return problems


def as_date(day: str) -> date:
    try:
        return date.fromisoformat(day)
    except ValueError:
        raise ValueError(f"The day given to this step is not a date like 2026-12-23: {day!r}") from None


def today() -> str:
    """The date in New York. The city's day is not over yet when a computer elsewhere already shows the next date."""
    return datetime.now(ZoneInfo("America/New_York")).date().isoformat()


def finished(root: Path = RAW) -> list[str]:
    return sorted(p.parent.name for p in root.glob("*/manifest.json"))


def latest(root: Path = RAW) -> str:
    days = finished(root)
    if not days:
        raise FileNotFoundError("There is no finished copy yet. Run: python -m property_platform.download get")
    return days[-1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["get", "check"])
    parser.add_argument("--day", help="YYYY-MM-DD. For get: today, or the day of the copy to continue.")
    options = parser.parse_args()
    if options.what == "get":
        snapshot(options.day or today())
    day = options.day or latest()
    problems = check(day)
    print("\n".join(problems) if problems else f"OK: the copy of {day} is complete and unchanged.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
