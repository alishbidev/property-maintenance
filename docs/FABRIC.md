# Run it in Microsoft Fabric

**Audience:** whoever wants to run the pipeline in a Fabric workspace instead of Databricks.

**Status: prepared, not yet run in Fabric.** The code and the notebook are tested on GitHub with real Delta tables and the versions of Fabric's Runtime 2.0 (Spark 4.1, Delta 4.2, Python 3.13, Java 21). Sign-in, the lakehouse and the schedule can only be tested in a real workspace.

The PySpark code is the same everywhere. Only the place of the files and tables differs.

| | On a computer | Databricks | Fabric |
| --- | --- | --- | --- |
| Downloaded copies | `data/` | Volume `raw` | `Files/raw` in the lakehouse |
| Tables | Parquet folders | Delta, `workspace.property` | Delta, schema `property` in the lakehouse |
| Started by | A command | A job | The notebook `fabric/property_daily.ipynb` |

## What you need

- **A Fabric workspace with a capacity.** Microsoft offers a [60-day trial](https://learn.microsoft.com/en-us/fabric/fundamentals/fabric-trial). It needs a work or school account. With a personal address, follow [Microsoft's steps](https://learn.microsoft.com/en-us/fabric/fundamentals/free-trial-account-personal-email); they start with an Azure account, and may ask for a payment card. A new account may be refused the trial.
- **When the trial ends,** the tables stop working and can be deleted after 14 days. The city can't send old statuses again, so download `Files/raw` first if you want to keep the history.

## Set up

1. Build the package on your computer: `.venv\Scripts\python -m build --wheel --outdir dist`
2. In Fabric, create a workspace, then a lakehouse with **lakehouse schemas** switched on.
3. In the lakehouse, make a folder `Files/wheels` and upload the `.whl` file from `dist`.
4. Import `fabric/property_daily.ipynb` as a notebook, and attach the lakehouse as its default.
5. Check that the workspace uses **Runtime 2.0**. The older 1.3 doesn't fit.
6. Run all cells. The last one prints a row count and a fingerprint for each table.
7. If all is well, open **Schedule** and choose once a day, at 9 p.m. New York time.

**To start with the same history as elsewhere,** upload the folders of `data/raw` to `Files/raw/copies` before the first run.

## Compare with another place

Load the same copies in both, then compare the output of `totals` ([how](DATABRICKS.md#compare-with-your-computer)). Equal lines mean equal tables.

## What is missing

- The app reads Databricks only.
- There is no Power BI report. The `gold_` tables are ready for one.
- No email is sent by our code when a run fails. Set up a failure notification in the notebook's schedule.

## Remove it

Delete the workspace in Fabric. That permanently deletes the tables and saved copies in it. If you made an Azure account only for this, cancel the subscription there too.
