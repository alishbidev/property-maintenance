# Property maintenance

Which repairs are overdue in New York City housing, where, what did they cost, and why did the cost change? Built from the city's public records, starting with the Bronx.

**Status:** stage 3 of 5. The pipeline runs on one computer and on Databricks. There are no app pages yet.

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

This needs Java 17 and takes one to two minutes. It builds the tables and prints the main results: overdue repairs, the buildings with the most of them, and what changed the monthly cost. To build up a history, download and load a new copy on another day.

## Read more

- [Data report](docs/DATA_REPORT.md): what the data can and can't say, and the rules that follow from it
- [Pipeline guide](docs/PIPELINE.md): the steps, tables, history and checks
- [Run it on Databricks](docs/DATABRICKS.md): the two jobs, how to compare results, and how to remove everything

## Source and terms

Data: New York City Department of Housing Preservation and Development, through [NYC Open Data](https://opendata.cityofnewyork.us/), which states "There are no restrictions on the use of Open Data." The data is not in this repository. `src/property_platform/order_categories.csv` is taken from the city's data dictionary for violations, with extra spaces removed and two columns left out.

This project is not connected to the city.
