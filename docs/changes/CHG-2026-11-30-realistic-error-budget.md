# CHG-2026-11-30: API error budget on awake time, with a policy

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [Error budget policy](../observability/error-budget-policy.md); [ADR-006](../decisions/ADR-006-alerting-policy.md); [CHG-2026-11-22](CHG-2026-11-22-burn-rate-data-guard.md) |
| Configuration items | `monitoring/prometheus/rules/api-availability-slo.yml`, `rules/planned-maintenance.yml` (new); Grafana `platform-reliability` dashboard; Prometheus TSDB (backfilled series `sli:api_availability:good_ratio_30s`) |
| Implemented by | Ansible `13-monitoring.yml`; `promtool tsdb create-blocks-from rules` for history |
| Risk | **Moderate.** It changes when the API pages fire. Every existing detection test is kept, and the 5-minute MTTD test still passes. The backfill writes blocks into the live TSDB |
| Error budget at approval | Not measured yet: this change defines it |
| Pull request | [#24](https://github.com/ManuJacks/kubernetes-in-finance/pull/24) |
| Status | **Implemented 2026-11-30 04:36Z** at the platform owner's request ("make my error budget much more realistic given this host sleeps all the time") |

## Justification

The 99.9% SLO had a budget of −1,387% on 2026-11-30, a number that
decided nothing. Measured over 21 to 30 November:

- The host was awake 77.7 hours out of 201 (about 280 hours per 30 days).
- Every one of the 8 resumes failed exactly one probe.
- 99.9% of the awake time is 17 minutes a month; one multipassd crash
  costs 12.7.

## Implementation

1. New base SLI `sli:api_availability:good_ratio_30s`: the share of probes
   that succeeded in each 30 seconds. It's left out for the first 5 minutes
   after a gap and during declared maintenance. The windows, the remaining
   budget and its minutes are all derived from it.
2. Target 99%. Burn-rate thresholds computed on 280 awake hours: fast
   0.056 and slow 0.0233. Fast-burn `for` reduced from 2 to 1 minute, so a
   full outage still pages within 5 minutes.
3. New ticket `ApiAvailabilityBudgetExhausted`: the policy's freeze trigger.
4. `planned-maintenance.yml`, with no windows, and `tests/test_error_budget.py`
   to enforce its limits.
5. History: the base rule backfilled from 2026-11-21 19:30Z to 04:37:00Z,
   just before the first live value at 04:37:02Z, so the windows do not
   double-count.

## Verification

| # | Check | Result |
|---|---|---|
| V1 | `promtool test rules` (CI), including new tests for resume grace, an outage that starts at resume, maintenance, exhaustion and the budget in minutes | PASS |
| V2 | Rule groups load with no `lastError` | PASS |
| V3 | Backfill joins the live series: `count_over_time(...[30d])` jumps from 5 to 9,325 values (77.7 h) once the blocks are loaded | PASS |
| V4 | No burn-rate alert fires on today's data: 6 h error ratio 0 | PASS |
| V5 | State recorded in the policy: remaining −46% (−21.5 min) | Recorded |

## Backout

Revert the pull request and run `13-monitoring.yml`. The backfilled series
does no harm on its own, but it can be removed with
`promtool tsdb` delete-series or by deleting its blocks (listed with
`promtool tsdb list`, all with min time before 2026-11-30 04:37Z and a
single series).

## Post-implementation review

| Question | Answer |
|---|---|
| Implemented as planned? | Yes, apart from one step: the first backfill ran `promtool` inside the Prometheus container, and the kernel stopped it at the container's 400 MiB limit after 11-28 (`oom-kill ... task=promtool`). Prometheus itself was not killed and did not restart. The partial output was deleted and the backfill re-run in a separate container (`-m 1g`, same volume, user 65534) |
| Success check met? | Yes: V1–V5 |
| Lesson | Never run a heavy one-off tool inside a service's memory limit: when the limit is hit, the kernel may kill the service rather than the tool |
