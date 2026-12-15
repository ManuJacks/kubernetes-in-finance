# CHG-2026-12-14: each drill is overdue on its own schedule

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (corrective) |
| Related records | [ADR-006](../decisions/ADR-006-alerting-policy.md) (one row added, one clarified); [Vault restore drill runbook](../runbooks/vault-restore-drill.md) ("Monthly") |
| Configuration items | `monitoring/prometheus/rules/drills.yml`; `monitoring/prometheus/tests/rules.test.yml` |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo), or with [CHG-2026-12-14-prometheus-retention](CHG-2026-12-14-prometheus-retention.md)'s run if both are merged first |
| Risk | **Low.** Prometheus restarts once (about 10 s). One alert narrowed, one added |
| Error budget at approval | Prometheus reads **Healthy**, which is wrong ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)); by the records **Exhausted** until at least 2026-12-31. Allowed under freeze exception 3: host monitoring, off the API path, undone by reverting |
| Requested by | Platform owner, 2026-12-14 ("start on 1 and 2"); prepared by Claude |
| Status | **Applied 2026-12-15 04:55Z** with CHG-2026-12-14-prometheus-retention's run (playbook 13, `failed=0`). D1 and D2 passed |

## Justification

`PlatformDrillOverdue` used one limit, 8 days, for every drill except the
workload node-loss drill. That suits the weekly etcd restore drill (a timer).
The Vault restore drill is **monthly** by its runbook and run by hand, so
the alert raised a false ticket 8 days after each run, three weeks in four.
It fired on 2026-12-14 (Vault drill last run 2026-12-05) and before that
after the 2026-11-27 run. A ticket that is wrong most of the month teaches
the owner to ignore drill tickets (ADR-006, alert review).

## Design

| Alert | Drills | Limit | As |
|---|---|---|---|
| `PlatformDrillOverdue` | Weekly (today: `etcd_isolated_restore`) | 8 days | Before, minus the Vault drill |
| `VaultRestoreDrillOverdue` (new) | `vault_snapshot_restore` | 35 days | `WorkloadRecoveryDrillOverdue`, the other monthly drill |

A new drill is weekly unless it is excluded and given its own alert.

## Test plan

| # | Test | Pass when |
|---|---|---|
| D1 | CI promtool: 2026-12-14 replayed. Vault drill 9 days old: no ticket (it raised one before); etcd drill 9 days old: ticket as before; Vault drill 34 days: none; 36 days: `VaultRestoreDrillOverdue`. ADR-006 inventory test | CI green |
| D2 | After playbook 13 | `PlatformDrillOverdue` resolved; `VaultRestoreDrillOverdue` inactive (the Vault drill is due by 2027-01-09) |

## Backout

Revert and re-run playbook 13.

## Results (2026-12-15)

| # | Result |
|---|---|
| D1 | CI green on #74 |
| D2 | All eight `recovery-drills` rules loaded `ok`. `PlatformDrillOverdue` inactive, and Alertmanager holds no drill alert (only `Watchdog`). `VaultRestoreDrillOverdue` inactive: the Vault drill is 9.4 days old, due by 2027-01-09. The etcd drill is 1.6 days old |
