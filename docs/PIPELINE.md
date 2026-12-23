# Pipeline guide

**Audience:** anyone who runs the pipeline or uses its tables.

```powershell
.venv\Scripts\python -m property_platform load      # load every copy that isn't loaded yet, then print the main results
.venv\Scripts\python -m property_platform show      # print the results again
.venv\Scripts\python -m property_platform rebuild   # start the tables over from all saved copies
```

A load takes one to two minutes and needs Java 17. Some Spark messages at the start mention `winutils` or a missing path. They are harmless.

## The steps

Each step publishes its tables only after its checks pass. If a check fails, the load stops, and the tables of that step and later ones stay as they were.

1. **Copy:** confirm that the downloaded files are complete and unchanged.
2. **Clean:** turn text into dates, amounts and clear names. No row is dropped.
3. **History:** compare with the previous copy and keep every version.
4. **Results:** overdue repairs and monthly cost.

## The tables

On your computer they are in `data/tables`, outside Git. On Databricks they are in the schema `workspace.property`.

| Table | One row per |
| --- | --- |
| `silver_violations`, `silver_problems`, `silver_repair_orders`, `silver_buildings` | Record in the newest copy |
| `history_violations`, `history_problems`, `history_repair_orders` | Version of a record |
| `gold_overdue_by_building` | Building and danger level |
| `gold_overdue_by_category` | Kind of repair and danger level |
| `gold_overdue_by_copy` | Copy and danger level: the trend over time |
| `gold_violation_changes` | Copy, danger level and kind of change |
| `gold_monthly_cost` | Month, kind of work and community board |
| `gold_cost_changes` | Settled month and kind of work: what it added or took away |
| `loaded_copies` | Copy that is in the history |
| `pipeline_runs` | Load, including failed ones |

## How history works

A version is valid from the copy of `valid_from` up to, but not including, the copy of `valid_to`. The current version has no `valid_to`.

- **The first copy is only a starting point.** Changes appear from the second copy on. If days are skipped, a change is dated to the next copy.
- **"No longer listed"** means a record is missing from the newer copy. For violations from before 2024, it most likely means closed, because we download only the open ones.
- **Loading the newest copy again** gives the same result. An older copy is refused.
- **A missed copy is caught up:** a load takes every waiting copy, oldest first. If one of them can't be loaded, it blocks the newer ones. `load --day` with a newer day skips it.

## The rules

They come from the [data report](DATA_REPORT.md).

- **Overdue:** open, and due before the day of the copy. A postponed date replaces the original.
- **Cost:** completed contractor orders, without $1 orders, in the month the order was created.
- **Settled:** at least six months before the month of the copy. Only settled months are compared.
- **Names for kinds of work** are ours. The city's guide doesn't explain its codes, so a code we don't know is shown as it is (`STOPAG`).

## The checks

**These stop the load:** row counts that differ from the copy, a repeated or missing number, an unknown danger level or status, an unreadable date or amount, a history that doesn't match the copy, and results that don't add up to the records behind them.

**These only warn:** oddities that the first copy already had, when there are more than before. For example, 1,018 violations, all inspected before 2008, are due before their own inspection date.

## Why it is built this way

- **Spark,** so that the same code runs on a computer and [on Databricks](DATABRICKS.md).
- **No separate raw tables.** The downloaded files never change and have fingerprints, so they serve that purpose.
- **A bad value stops the load** instead of being set aside. A row set aside would look like a violation that had disappeared, and the history would be wrong.
- **Full copies, not only changes.** The city doesn't publish what changed, so we compare whole copies.
