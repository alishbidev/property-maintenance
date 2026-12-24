# Walkthrough

**Audience:** anyone who wants to see what this project does. Nothing to install.

The data is real: the repairs New York City ordered in the Bronx, and what it paid when owners didn't do them. The pictures were taken on 24 December 2026 and show the copy of 23 December.

## 1. See which repairs are late

![601,774 violations are overdue in 23,192 buildings, listed by danger level and kind of repair](images/late-repairs.png)

601,774 violations are overdue, and 171,121 of them are immediately hazardous. The page also says what the number can't tell: some were probably repaired without the city being told. No AI is used here.

## 2. Find out why the cost changed

![Repair cost rose by $955,496 in January 2025, mostly because of three demolitions](images/cost-changes.png)

In January 2025 the monthly cost more than tripled. Three demolitions explain $573,796 of the $955,496. The parts add up exactly to the change. The newest months are left out, because their orders are still being completed.

## 3. Ask your own question

![A question about monthly repair cost in 2025, answered with a sentence and a line chart](images/ask.png)

An AI writes the query, and code checks it before it runs. It can only read the result tables. Every number in the answer is compared with the result. [How it works](APP.md#ask-your-data)

## 4. Learn why a job failed

![A failed run explained: a saved copy is damaged, with three steps to fix it and the log line that shows it](images/failed-runs.png)

This failure was caused on purpose, by damaging a small test copy. The AI picks a cause from a fixed list, and the page shows the log line behind it. [How it works](APP.md#failed-runs)

## 5. Compare heating problems with the weather

This result is in the tables, not in the app yet.

November 2026 was 3.2 degrees Celsius warmer than the November before. That alone would usually mean 1,678 fewer heating problems. The real fall was 805, so something else pushed the number up.

Counting reports would have shown a **rise** of 17%, because the city marks repeated reports late. Counting each building once a day avoids that. [The full comparison](DATA_REPORT.md#weather-explains-most-heating-problems)
