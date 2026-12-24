# App guide

**Audience:** anyone who uses the app or wants to know how far to trust it.

## Start it

You need a Databricks workspace with the tables in it ([how](DATABRICKS.md)), and to be signed in with `databricks auth login`. In the project folder:

```powershell
.venv\Scripts\python -m pip install -e ".[ai]"
.venv\Scripts\python -m streamlit run apps/property/app.py
```

The app runs on your computer only. The first page can take a minute while the database starts.

## The pages

| Page | What it answers | Uses AI? |
| --- | --- | --- |
| Ask your data | Your own question about overdue repairs or cost | Yes, to write the query and one sentence |
| Late repairs | What is overdue, how dangerous it is, what falls due next | No |
| Cost changes | What drove a change in monthly repair cost | No |
| Failed runs | Why a Databricks job failed, and what to do | Yes, to choose a cause from a fixed list |
| Usage and cost | What the workspace used, at list prices | No |
| Project documents | How the project works | Yes, with a checked quote |

No page changes data, reruns a job or changes a setting.

## Ask your data

The AI writes one query. Before it runs, code checks it:

- It may only read the six result tables.
- It may not add up things that would be counted twice, such as a building's homes once per danger level.
- It may return at most 200 rows.

After it runs, every number in the answer's sentence is compared with the result. If one doesn't match, a plain sentence is shown instead. The page always shows the definition used and the query.

It can't answer questions about tenants, owners or single violations, about the future, or about anything outside the Bronx.

## Late repairs

**Overdue** means open in the city's records, with a due date that has passed. Some were probably repaired without the city being told. Violations where the owner reported a repair have their own column.

The city's danger levels are A (not hazardous), B (hazardous) and C (immediately hazardous). Level I is information only.

The history starts with the first copy on 23 December 2026, and each evening adds a day. Until there are two copies, the page shows no trend.

## Cost changes

The page compares a month with the month before. The kinds of work add up exactly to the change, and so do the districts. If they don't, the page shows an error and no figures.

The newest six months are left out, because many of their orders are not finished and the cost would look too low. Demolitions are named separately: one can cost more than all other work in that month.

**An AI version was tried and dropped.** It put the facts into words for all 29 months. 4 of its texts failed the checks, and some that passed were still wrong, for example saying that lead paint removal and general repairs "contributed" to the rise of June 2025, when both had fallen. Fixed sentences are always right, so the page uses those. The AI's texts are kept in `evals/results/2026-12-23_cost_wording_by_ai.json`.

## Failed runs

Pick a failed job run and the page explains it in plain words, with the log lines that show it and the steps to take.

- **If a quality check failed,** that check decides the cause. The AI can't overrule it.
- **For any other error,** the AI chooses from a fixed list of causes and must point to the lines that show it.
- **The steps come from a list written in advance,** never from the AI.
- **Email addresses, keys, the workspace address and user names are removed** before the AI sees the log.

## Usage and cost

The page reads a summary that you make with your own login:

```powershell
.venv\Scripts\python -m property_ai.usage refresh
```

It covers **the whole workspace, other projects included**, at Databricks' list prices. On the free edition you pay nothing.

## Project documents

Ask how the project works. The AI answers only from this project's own documents and must quote them. Code checks that the quote is really there and that every number in the answer is in the quoted section. If the documents don't cover a question, the page says so.

## Test results

Scored on 23 December 2026 with the model `databricks-qwen3-next-80b-a3b-instruct`. The first score on questions the AI had not been tuned on is the honest one.

| Page | First score | After fixes | New cases, written before the fix was tested |
| --- | --- | --- | --- |
| Ask your data | 27 of 30 | 30 of 30 | 13 of 13 |
| Failed runs | 16 of 18 | 17 of 18 | 6 of 7 |

- **Ask your data:** one of the three misses was a wrong total. The query checker now refuses that kind of query.
- **Failed runs:** the failures were made by really breaking the pipeline on tiny copies. What remains: when an error message says nothing useful, such as "Unexpected state 7", the AI tends to call it a bug in the code instead of "not clear".

All questions, failures and answers are in `evals/`.

## Test results of the documents page

| Questions | First score | With the final version |
| --- | --- | --- |
| First set | 24 of 26 | 25 of 26 |
| Second set | 6 of 10 | 9 of 10 |
| Third set | 10 of 14 | 13 of 14 |
| Fourth set, written for the final version | **12 of 12** | |
| Fifth set, about the weather and Fabric guides | **8 of 9** | |

- **After the weather and Fabric guides were added,** all sets were scored again: 25 of 26, 8 of 10, 13 of 14 and 12 of 12. The second set lost one. The failed runs page, which got one new cause, kept its scores.
- **After the new front page and walkthrough (24 December),** all sets were scored again. The fourth set lost one (11 of 12), and the others kept their scores.
- **What went wrong at first:** the page said "the documents don't cover that" to questions whose answer is "no, that is a stated limit", such as whether Queens is included. Two fixes failed on the next set. The third worked: the AI looks at the stated limits separately, and code accepts its "no" only with a correct quote.
- **What remains:** it still misses some questions about older months. One "no" was right but gave the wrong reason. Read the quote.
- **It never answered a question that the documents don't cover,** in 26 such questions.

This section is left out of the page's own search, because it describes the test questions.

## Good to know

- **Which login does the app use?** Your own, unless you set up the separate read-only one. See [below](#a-separate-login-for-the-app).
- **Every AI request is logged** on your computer in `data/ai_audit/requests.jsonl`, outside Git: the question, the query, the answer and the tokens used.
- **The free edition has a daily limit.** If the AI is busy, the page says so and shows no answer. All projects in the workspace share the limit.
- **Test records are not kept in MLflow.** The result files in this repository are enough for a project of this size.

## A separate login for the app

Optional. Without it, the app uses your own login, which could change tables. The query checker prevents that, but a login that isn't allowed to is safer. You must be an administrator of the workspace:

```powershell
.venv\Scripts\python -m property_ai.app_login setup   # create the login; it can read the results and nothing else
.venv\Scripts\python -m property_ai.app_login key     # save its key on this computer; it works for a year
.venv\Scripts\python -m property_ai.app_login check   # prove what it can and can't do
```

Restart the app afterwards. `app_login remove` deletes the login again.

Checked on 23 December 2026: the login can read the eight tables that the pages use. It was refused changing, adding and deleting rows, making a table, and reading single violations, the history, another project's tables and the billing records. It still works after the daily job has rewritten the tables. The key stops working after a year: delete the login and the `[property-app]` section, then run the three commands again.
