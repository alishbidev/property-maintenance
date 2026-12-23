# Run it on Databricks

**Audience:** the owner of the Databricks workspace. The free edition is enough. It is for non-commercial use, and all projects in it share one daily allowance.

## Set up

Install the [Databricks CLI](https://docs.databricks.com/dev-tools/cli/install.html) and sign in with `databricks auth login --host https://<your-workspace-url>`. Then run:

```powershell
.venv\Scripts\python -m build --wheel --outdir dist
databricks bundle deploy -t dev
```

Everything goes into the schema `workspace.property`. The downloaded copies are in its volume, under `/Volumes/workspace/property/raw/copies`.

## The jobs

| Job | What it does | Start it with |
| --- | --- | --- |
| `property-daily` | Downloads today's copy from the city, then loads every copy that isn't loaded yet, then adds the newest weather | `databricks bundle run property_daily -t dev` |
| `property-rebuild` | Builds all tables again from every saved copy, for example after a rule has changed | `databricks bundle run property_rebuild -t dev` |

- **The daily job runs every evening at 9 p.m. New York time.** To stop it, open the job in Databricks and choose **Pause** under Schedules, or set `pause_status: PAUSED` in `databricks/property_daily.job.yml` and deploy again. The rebuild job runs only when you start it.
- **"Today" is the date in New York.** The copy holds records up to the day before.
- **Running the daily job twice on one day is safe.** A finished copy is not downloaded again.
- **A daily run takes about 8 minutes** and saves about 36 MB.
- **If only the `weather` task fails,** the city's tables are complete and up to date. The next run tries the weather again.
- **If a job fails,** Databricks emails whoever deployed it. The next daily run continues an unfinished download of the same day and loads any copy that was missed.
- **To try a job without touching the real tables,** add `--params schema=property_test`.

## Compare with your computer

Load the same copies in both places. On Databricks, the task `totals` of `property-rebuild` prints a row count and a fingerprint for each table. This prints them for your computer:

```powershell
.venv\Scripts\python -m property_platform totals
```

Equal lines mean equal tables.

## Remove it

**This permanently deletes the tables and the saved copies.** The city's older statuses can't be downloaded again, so the history would be lost.

```powershell
databricks bundle destroy -t dev
databricks schemas delete workspace.property --force
```

If you made a separate login for the app, delete it with `.venv\Scripts\python -m property_ai.app_login remove`, then delete the section `[property-app]` from the file `.databrickscfg` in your user folder. On your computer, delete the project folder: the copies, tables and logs are all inside it, in `data`.

