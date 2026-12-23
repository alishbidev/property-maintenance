# Property maintenance

Which repairs are overdue in New York City housing, where, what did they cost, and why did the cost change? Built from the city's public records, starting with the Bronx.

**Status:** stage 1 of 5. The data is downloaded and studied. There is no pipeline or app yet.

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

## Read more

- [Data report](docs/DATA_REPORT.md): what the data can and can't say, and the rules that follow from it

## Source and terms

Data: New York City Department of Housing Preservation and Development, through [NYC Open Data](https://opendata.cityofnewyork.us/), which states "There are no restrictions on the use of Open Data." The data is not in this repository. `reference/order_categories.csv` is taken from the city's data dictionary for violations, with extra spaces removed and two columns left out.

This project is not connected to the city.
