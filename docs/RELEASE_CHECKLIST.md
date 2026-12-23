# Release checklist

**Audience:** whoever publishes a new version.

1. Tests pass on GitHub for the change.
2. If a rule changed: rebuild on your computer, and compare the totals before and after. Explain every difference.
3. If the AI part changed: score it again on all questions and save the results in `evals/results`. Report the first score, not only the best one.
4. Open every page of the app and look at it.
5. Check that no private details are in the change: email addresses, keys, the workspace address, tenants' details.
6. Merge, then build and deploy as in [Run it on Databricks](DATABRICKS.md).
7. Start `property-daily` once and check that it finishes.
8. If tables changed on Databricks: run `property-rebuild` and compare its totals with your computer's.

## Known limits

- The Bronx only. Other boroughs need their own download and a new look at the data.
- The city shows only today's status, so the history starts on 23 December 2026.
- Cost is the amount first agreed. The city's field for later price changes is empty.
- The app runs on one computer, for one person. It has no user accounts.
- Weather comes from one station in Manhattan and arrives about two weeks late. The app has no page for it yet.
- The Microsoft Fabric version is prepared but has not run in Fabric ([guide](FABRIC.md)). There is no other Azure version.
- Databricks' free edition is for non-commercial use.
