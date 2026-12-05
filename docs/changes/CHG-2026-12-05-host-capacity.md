# CHG-2026-12-05: host capacity model, memory alerts, and an alert for unrecorded budget burns

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md) (actions 2 and 3); [capacity model](../architecture/capacity-model.md); [error budget policy](../observability/error-budget-policy.md#every-incident-record-states-the-budget-it-consumed); [CHG-2026-12-05-host-memory-guard](CHG-2026-12-05-host-memory-guard.md); [ADR-006](../decisions/ADR-006-alerting-policy.md) |
| Configuration items | Host Prometheus: `rules/resource-limits.yml` (group `host-capacity`: `host:memory_headroom_bytes`, `HostMemoryHeadroomLow`, `HostMemoryExhaustionPredicted`), `rules/api-availability-slo.yml` (`sli:api_availability:failed_minutes:24h`, `ApiAvailabilityBurnNeedsRecord`) |
| Implemented by | Ansible `13-monitoring.yml` (role `monitoring`, unchanged), run by the platform owner after merge together with the post-merge steps of #39 and #41 |
| Risk | Low. Two recording rules and three alerts are added; nothing is removed or loosened. Prometheus and Alertmanager restart once (about 10 s without scrapes). New page: `HostMemoryExhaustionPredicted`, backtested at 3 pages in 13 days, all real exhaustion trends |
| Error budget at approval | **Exhausted**, −103.6 min, 97.1 counted hours (2026-12-05 19:41Z). Allowed under freeze exceptions 1 and 3: it addresses what spent the budget (INC-2026-12-01: host memory exhaustion, then an unrecorded burn), and it changes host Prometheus only, off the API path; backout is reverting the rule files and rerunning the play |
| Status | **Implemented 2026-12-05 20:07 UTC** (`13-monitoring.yml`, run by the platform owner). Approved by the owner the same day ("close gaps 1 and 2 right now") |

## Why

On 2026-12-01 the host ran out of memory. The only page,
`NodeMemoryPressureCritical`, fired at 16:10Z, 7 minutes after the OOM kill.
The burn-rate pages then fired, but no incident record was opened for four
days. The host's memory budget (INC action 2) had not been decided.

## What changes

1. **Capacity model** (`docs/architecture/capacity-model.md`): platform VMs
   capped at 10.5 GiB (10.4 GiB today), a 6 GiB reserve of memory and swap,
   and the rules for what happens when the reserve is spent.
   `tests/test_capacity_model.py` fails if Terraform's VM sizes exceed the
   ceiling, or if the model and the alerts disagree.
2. **`HostMemoryHeadroomLow`** (ticket): `MemAvailable + SwapFree` under 6 GiB
   for 10 minutes, before earlyoom acts at about 4 GiB.
3. **`HostMemoryExhaustionPredicted`** (page): headroom under 3 GiB and
   falling to zero within the hour at the 30-minute trend, for 5 minutes.
4. **`ApiAvailabilityBurnNeedsRecord`** (ticket): more than 30 failed
   minutes of counted time in 24 hours, the error budget policy's trigger
   for a record.

## Verification and evidence

| # | Check | Result |
|---|---|---|
| V1 | `promtool test rules`: each new alert fires on its input and stays quiet on a near miss (40 vs 20 minutes down; steady 5 GiB vs a falling trend) | PASS |
| V2 | Backtest of `HostMemoryExhaustionPredicted` on 2026-12-01 | Pages at 15:37Z, **27 minutes before** the 16:03:48Z OOM kill. The existing page came 7 minutes after it |
| V3 | Backtest of `HostMemoryExhaustionPredicted`, 2026-11-22 to 2026-12-05 | 3 pages (11-27, 12-01, 12-02), all real exhaustion trends under the old 8 GiB swap; none since swap was enlarged |
| V4 | Backtest of `ApiAvailabilityBurnNeedsRecord`, same period | 2 tickets: 2026-11-29 20:30Z (the DR exercise, already recorded) and 2026-12-01 17:30Z (INC-2026-12-01, then unrecorded for four days) |
| V5 | A swap-thrashing alert was considered: sustained swap-in above 1000 pages/s for 15 minutes never happened in the period, 2026-12-01 included, so none was added | Not added |
| V6 | After the owner ran `13-monitoring.yml` (2026-12-05 20:07 UTC): `HostMemoryHeadroomLow`, `HostMemoryExhaustionPredicted`, `ApiAvailabilityBurnNeedsRecord` and both recording rules in `/api/v1/rules` with health `ok`; all three alerts inactive | PASS |

## Backout

Revert the pull request and rerun `13-monitoring.yml`.
