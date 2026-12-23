# Data report

**Audience:** anyone who wants to know how far to trust the figures. Based on the copy of 2026-12-23: the Bronx, 2,300,072 rows.

**Result: the data can answer the project's questions, if the rules below are kept.**

## What we have

| Dataset | Rows | Covers |
| --- | --- | --- |
| Violations | 996,008 | Inspected since January 2024 |
| Older open violations | 317,101 | Inspected before 2024, still open. The oldest is from 1967. |
| Problems reported by tenants | 910,037 | Received since January 2024, in 543,418 complaints |
| Contractor orders | 22,871 | Created since January 2024 |
| Handyman orders | 2,323 | Created since January 2024 |
| Buildings | 51,732 | All in the Bronx |

Every row count equals the city's. No ID appears twice. All rows match a building on the list, except 99 problems and 95 older violations.

## Can it answer the questions?

| Question | Answer | Condition |
| --- | --- | --- |
| What is overdue, and where? | **Yes** | Include the older violations |
| What falls due next? | **Yes** | 20,377 recent violations fall due in the next 30 days |
| What did repairs cost? | **Partly** | Completed contractor orders only, at the amount first agreed |
| Why did the cost change? | **Yes** | Leave out the newest six months, and show demolitions separately |
| How has the overdue total changed over time? | **Not yet** | The city shows only today's status. Our own daily copies will build the history. |
| How many homes are empty? | **No** | Not in the data |

## What we found

### Starting in 2024 would have hidden half of the problem

The plan was to take records since 2024. But 296,058 older violations are still open and overdue, next to 305,716 recent ones: **601,774 in total, in 23,192 buildings**. Without the older ones, 4 of the 10 buildings with the most overdue dangerous violations would have been wrong. They are now included.

### "Overdue" is what the records say

| Danger level | Overdue |
| --- | --- |
| C, immediately hazardous | 171,121 |
| B, hazardous | 308,771 |
| A, not hazardous | 121,847 |
| I, information only | 35 |

For 87,186 of them the owner has reported a repair at some point, but the violation is still open. The report may have been late, incomplete, refused or not yet checked. These need their own line on any page.

### Half of the order amounts were never spent

Contractor orders add up to $49.2 million, but only **$21.7 million** (11,938 orders) is marked completed. Many others ended because nobody opened the door, the owner refused, or the owner made the repair. In 8,028 orders the contractor may be owed a visit fee; its amount isn't given.

### Recent costs always look too low

It takes months to finish an order. About 50 to 60% of a month's orders end up completed, but only 35% so far for October and 23% for November 2026. **A drop in recent cost is not real.** Comparisons stop six months before the copy, so at June 2026.

### A few demolitions can swamp everything else

11 completed demolitions are 19% of the cost. In June 2025 cost rose by $232,046: demolition added $325,285, while all other work together fell by $93,239. They are shown separately.

### A real cost increase can be explained

From February to March 2026, cost rose by $290,969: lead paint removal $101,114, elevators $97,548, general repairs $63,693, plumbing $34,200 and electrical work $10,565, with small changes elsewhere. The parts add up exactly.

### Smaller points

- **Later price changes are missing.** The city's guide says they exist, but the field is zero in every row, so final cost may differ.
- **180 orders have an amount of $1.** Most are utility bills, which the city records that way. They are not real costs.
- **Work by the city's own staff** costs little here: $94,543 in charges in three years.
- **17% of reported problems are marked as duplicates.** Counts of problems leave them out.
- **Every violation has a repair category,** using the city's list of order numbers.
- **1,018 older violations have a due date before their inspection date.** All were inspected before 2008. They count as overdue either way.
- **Some records arrive late.** The newest violation is from 21 December, a day behind the newest complaint. A second download on 23 December had 1,188 more problems than one a few hours earlier, all received before that day. The next copy picks up such rows.

## Rules for the next stages

1. **Overdue:** status is open, and the due date is before the day of the copy. A postponed date replaces the original one.
2. **Cost:** the agreed amount plus any price change, for orders marked completed, in the month the order was created. $1 orders are left out.
3. **Cost comparisons:** settled months only, with demolitions shown separately.
4. **Problems:** duplicates left out.
5. **History:** keep every status we see, because the city overwrites the old one.

## Privacy

Apartment numbers, the free text that can contain them, and whether a tenant was anonymous are never downloaded. Addresses are kept for buildings only.
