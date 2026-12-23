# Property maintenance

Which repairs are overdue in New York City housing, where, what did they cost, and why did the cost change? Built from the city's public records, starting with the Bronx.

On the copy of 23 December 2026: **601,774 violations overdue in 23,192 buildings**, 171,121 of them immediately hazardous. The city spent $21.7 million on completed repairs that owners didn't make, 19% of it on 11 demolitions.

Weather from a second publisher, the US weather service, shows how much of a rise in heating problems is simply the cold.

**Status:** complete. The pipeline runs on one computer and on Databricks, where it adds a new copy every evening. The app runs on your computer.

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

- [Data report](docs/DATA_REPORT.md): what the data can and can't say, and the rules that follow from it
- [Pipeline guide](docs/PIPELINE.md): the steps, tables, history and checks
- [App guide](docs/APP.md): the pages, the safeguards and the test results
- [Run it on Databricks](docs/DATABRICKS.md): the two jobs, how to compare results, and how to remove everything
- [Run it in Microsoft Fabric](docs/FABRIC.md): prepared, not yet run there
- [Release checklist](docs/RELEASE_CHECKLIST.md): what to do before a new version, and the known limits

## Source and terms

Data: New York City Department of Housing Preservation and Development, through [NYC Open Data](https://opendata.cityofnewyork.us/), which states "There are no restrictions on the use of Open Data." Weather: [NOAA National Centers for Environmental Information](https://www.ncei.noaa.gov/), Daily Summaries. The data is not in this repository. `src/property_platform/order_categories.csv` is taken from the city's data dictionary for violations, with extra spaces removed and two columns left out.

This project is not connected to the city or to NOAA.
