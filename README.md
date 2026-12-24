# Property maintenance

[![Tests](https://github.com/alishbidev/property-maintenance/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/alishbidev/property-maintenance/actions/workflows/ci.yml)

Which repairs are overdue in New York City housing, where, and why did their cost change? A data pipeline and an app with an AI assistant, built on the city's public records for the Bronx.

**[See the walkthrough](docs/WALKTHROUGH.md)**: what it does, in pictures. Nothing to install.

[![Repair cost rose by $955,496 in January 2025, mostly because of three demolitions](docs/images/cost-changes.png)](docs/WALKTHROUGH.md)

## What the data shows

On the copy of 23 December 2026:

- **601,774 violations are overdue** in 23,192 buildings. 171,121 of them are immediately hazardous.
- **The city spent $21.7 million** on completed repairs that owners didn't make. 11 demolitions took 19% of it.
- **Cold weather explains most heating problems, but not all.** November 2026 was 3.2 degrees Celsius warmer than a year before, yet heating problems fell only half as much as usual for such a difference.

## How it works

```mermaid
flowchart LR
    city["NYC housing records<br/>every evening"] --> pipe["PySpark pipeline<br/>copy → clean → history → results<br/>quality checks stop bad data"]
    noaa["NOAA daily weather"] --> pipe
    pipe --> tables[("Delta tables<br/>in Databricks")]
    tables --> check["Checks and<br/>calculations in code"]
    check --> app["Streamlit app"]
    model["AI model"] <--> check
```

**Built with:** Python, PySpark, Delta Lake, Databricks, Streamlit, pytest and GitHub Actions.

- **History:** the city shows only today's status, so every evening adds a copy and records what changed.
- **Same result everywhere:** all 17 tables were compared between a computer and Databricks, and were equal.
- **The AI is checked:** it can't change data, and its numbers are compared with the query's result.

| AI page | Correct on questions it had not seen before |
| --- | --- |
| Ask your data | **27 of 30** at first, 13 of 13 new ones after fixes |
| Failed runs | **16 of 18** at first, 6 of 7 new ones after fixes |

[All scores and what still goes wrong](docs/APP.md#test-results)

**Status:** complete. The pipeline runs on one computer and on Databricks. The app runs on your computer. The [release checklist](docs/RELEASE_CHECKLIST.md) lists the known limits.

## Get the data

```powershell
py -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\python -m property_platform.download get
```

This takes about 12 minutes and 35 MB. It saves a fixed copy in `data/raw/<day>/` and compares every row count with the city's. A finished copy is never changed. If the connection drops, run the same command again and it continues; after midnight, add `--day` with the day it started.

```powershell
.venv\Scripts\python -m property_platform.download check   # is the copy still complete and unchanged?
.venv\Scripts\python -m property_platform.profile          # the figures behind the data report
.venv\Scripts\python -m pytest
```

## Load it

```powershell
.venv\Scripts\python -m property_platform load
```

To add the weather afterwards, run `.venv\Scripts\python -m property_platform weather`.

The load needs Java 17 and takes one to two minutes. It builds the tables and prints the main results: overdue repairs, the buildings with the most of them, and what changed the monthly cost. To build up a history, download and load a new copy on another day.

## Open the app

```powershell
.venv\Scripts\python -m pip install -e ".[ai]"
.venv\Scripts\python -m streamlit run apps/property/app.py
```

The app reads the tables on Databricks, so [set that up](docs/DATABRICKS.md) first. Its pages: ask a question in plain English, late repairs, cost changes, failed runs, usage and cost, and project documents. The [app guide](docs/APP.md) says how each works, what the AI may do, and how well it scored.

## Read more

- [Walkthrough](docs/WALKTHROUGH.md): the main results, in pictures
- [Data report](docs/DATA_REPORT.md): what the data can and can't say, and the rules that follow from it
- [Pipeline guide](docs/PIPELINE.md): the steps, tables, history and checks
- [App guide](docs/APP.md): the pages, the safeguards and the test results
- [Run it on Databricks](docs/DATABRICKS.md): the two jobs, how to compare results, and how to remove everything
- [Run it in Microsoft Fabric](docs/FABRIC.md): prepared, not yet run there
- [Release checklist](docs/RELEASE_CHECKLIST.md): what to do before a new version, and the known limits

## Source and terms

Data: New York City Department of Housing Preservation and Development, through [NYC Open Data](https://opendata.cityofnewyork.us/), which states "There are no restrictions on the use of Open Data." Weather: [NOAA National Centers for Environmental Information](https://www.ncei.noaa.gov/), Daily Summaries. The data is not in this repository. `src/property_platform/order_categories.csv` is taken from the city's data dictionary for violations, with extra spaces removed and two columns left out.

This project is not connected to the city or to NOAA.
