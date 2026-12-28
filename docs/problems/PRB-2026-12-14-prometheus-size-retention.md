# PRB-2026-12-14: Prometheus's size cap deleted the error budget's history

Written with the production-debug Problem template
(`docs/procedures/PROBLEM_RECORD_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).
Found by Claude on 2026-12-14 while ranking the owner's priorities: the
error budget read **+46.5 minutes, 100% remaining**, which the change
records said could not be true before 2026-12-29.

| Field | Value |
|---|---|
| State | Fix in Progress ([CHG-2026-12-14-prometheus-retention](../changes/CHG-2026-12-14-prometheus-retention.md), built; applied by playbook 13) |
| Related incident | **None.** The platform was healthy. The defect is in the monitoring, and it hid evidence rather than causing an outage, so it is a Problem (as [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)'s blind spot would have been without its RPO impact) |
| Configuration item | Monitoring: Prometheus storage (`monitoring_retention_size`, role `monitoring`) |
| Problem owner | Platform Engineering |
| Review date | 2026-12-14 |
| Known error | Yes: with a 1 GB size cap, Prometheus kept about 7 days, not the 35 configured as its retention time |
| Workaround | Until the history is whole again (about 2027-01-07): take the error budget state from the change and incident records, not from Prometheus. See Impact |

## Impact

- **The error budget read healthy while the freeze still held.** Since
  2026-12-10 19:30Z Prometheus has shown a positive budget, and since then
  `ApiAvailabilityBudgetExhausted` has not fired. By the records, the freeze
  holds until at least 2026-12-31 (below). A reader of the dashboard would
  have started the post-freeze changes early. Nobody did.
- **Evidence lost.** Everything before 2026-12-07 16:11Z: the probe data of
  the 2026-11-29 DR rehearsal and of INC-2026-12-01, earlier alerts
  (`ALERTS`, used by the fortnightly alert review), and drill history. The
  records hold the figures that were measured at the time; the raw data
  behind them is gone.
- **No outage.** Nothing on the platform was affected.

**The budget by the records.** The objective is 99% (1% of counted time).
Even at the 280 counted hours the thresholds assume, the allowance is 168
minutes. The records put at least 168 failed minutes inside the 30-day
window until 2026-12-29: the DR rehearsal (48.5, 2026-11-29), INC-2026-12-01
(about 103) and the 2026-12-02 host reboot (16.5). The budget is therefore
**Exhausted** until the DR leaves the window on 2026-12-29, and INC-2026-12-01
leaves it on 2026-12-31. The projected end of the freeze is unchanged: **not
before 2026-12-31**.

## Timeline (UTC)

| Time | Event | Source |
|---|---|---|
| 2026-11-21 | Monitoring deployed with `retention.time=35d` and `retention.size=1GB`. The size cap was never compared with the data rate | `git log` (7fb1428) |
| 2026-12-07 to 12-08 | Scrape identity (CHG-2026-12-07) and certificate expiry (CHG-2026-12-08) changes; series count unchanged in kind | Change records |
| 2026-12-09 01:47 | Budget read −98.6 minutes with 105.1 counted hours (recorded in CHG-2026-12-08-local-path-storage) | Prometheus |
| 2026-12-09 03:30 | Budget jumps from −98 to −58: the oldest blocks deleted (the DR rehearsal is no longer counted) | `slo:api_availability:error_budget_remaining_minutes` |
| 2026-12-10 19:30 | Budget jumps from −53 to **+44**: INC-2026-12-01's data deleted | Same |
| 2026-12-11 05:12 | Prometheus restarts (the size-retention counter restarts with it) | `docker inspect` |
| 2026-12-12 05:10, 2026-12-14 05:10 | Two more deletions by size | `prometheus_tsdb_size_retentions_total` |
| 2026-12-14 | Found while ranking priorities. Oldest data: 2026-12-07 16:11. Storage 822 MB of the 1 GiB cap | `prometheus_tsdb_lowest_timestamp_seconds`, storage metrics |

## Root cause and contributing factors

1. **The size cap was set by guess and never checked.** About 115 MB a day
   (blocks, WAL and head chunks, 2026-12-14) against 1 GB is about 7 days.
   Whichever limit is reached first wins, so the 35-day time limit never
   applied.
2. **Deletion by size is silent.** Prometheus logs "Deleting obsolete
   block" (as it does for routine compaction) and increments a counter.
   Nothing alerted on that counter.
3. **The budget cannot tell missing data from good data.** Losing the
   oldest blocks removes the failures *and* their counted hours, so the
   ratio improves. The coverage figure (PRB-2026-11-22 action 5) did fall,
   from about 117 to 77 counted hours, but nothing compares it with what
   was expected.
4. **No test linked the SLO window to the retention.** The rules ask for
   30 days; nothing checked that Prometheus keeps 30 days.

## Detection review

| Question | Answer |
|---|---|
| Did an alert fire? | No. Worse, `ApiAvailabilityBudgetExhausted` stopped firing |
| Should something have alerted? | Yes: deletion by size, and storage approaching the cap |
| How was it found? | By comparing the dashboard with the records, four days after the budget flipped |

## Actions

| # | Action | Type | Owner | Due | State |
|---|---|---|---|---|---|
| 1 | Size cap 10 GB: at least twice the measured need for 35 days, 10% of the host disk free. Time is the binding limit | Corrective | Platform Engineering | 2026-12-14 | Done (CHG-2026-12-14, applied 2026-12-15) |
| 2 | Alerts `PrometheusStorageNearSizeCap` (80% for 1 hour) and `PrometheusDataDeletedBySize` (tickets) | Detective | Platform Engineering | 2026-12-14 | Done (CHG-2026-12-14, applied 2026-12-15) |
| 3 | `tests/test_prometheus_retention.py`: retention time covers the SLO window; the size cap covers the retention time at twice the measured rate | Preventive | Platform Engineering | 2026-12-14 | Done (CHG-2026-12-14, applied 2026-12-15) |
| 4 | The error budget policy records the state from the records until the history is whole again (2027-01-07) | Corrective | Platform owner | 2026-12-14 | Done (policy entry 2026-12-14) |
| 5 | The next alert review (due 2026-12-19) covers only the retained period from 2026-12-07; it says so | Corrective | Platform owner | 2026-12-19 | Done ([review of 2026-12-23](../monitoring/alert-reviews/2026-12-23.md), 4 days late) |
| 6 | Re-measure the data rate at the 2026-12-19 alert review and after the ledger is deployed (new series); keep the test's figure current | Preventive | Platform Engineering | 2026-12-19 | Half: measured 2026-12-28, 1.41 GB (blocks and WAL) over 21.2 calendar days, about 67 MB a day, sleep included. Below the test's 115 MB, which stays as the safer figure. Open: again after the ledger is deployed |

Not proposed: recomputing the lost budget from the records into
Prometheus. The records already carry the figures, and back-filling a
metric from prose would make the dashboard look more certain than it is.
