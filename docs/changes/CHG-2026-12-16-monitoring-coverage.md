# CHG-2026-12-16: a coverage inventory, so no metric source goes quiet unnoticed

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (detective) |
| Related records | [PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md) (a source nothing watched); [alert review 2026-11-22](../monitoring/alert-reviews/2026-11-22.md) ("KPI 5 drill not yet run"); [ADR-006](../decisions/ADR-006-alerting-policy.md) (two rows added, three clarified) |
| Configuration items | `monitoring/prometheus/coverage.yml` (new); `tests/test_monitoring_coverage.py` (new); `monitoring/prometheus/rules/resource-limits.yml` (`HostNodeExporterDown`, `KubernetesCadvisorDown`); `monitoring/prometheus/rules/drills.yml` (three overdue alerts fire on absence); `monitoring/prometheus/tests/coverage.test.yml` (new) and `rules.test.yml`; CI promtool step; `docs/monitoring/README.md` |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus restarts once (about 10 s). One ticket is expected about an hour later (`WorkloadRecoveryDrillOverdue`, below); it is true |
| Error budget at approval | Prometheus reads **Healthy**, which is wrong ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)); by the records **Exhausted** until at least 2026-12-31. Allowed under freeze exception 3: host monitoring, off the API path, undone by reverting |
| Requested by | Platform owner, 2026-12-16 ("Let's build the coverage inventory test now"), after the second skills assessment; prepared by Claude |
| Status | **Applied 2026-12-16 15:12Z** (playbook 13, `failed=0`). C1 to C4 passed; the expected ticket fired |

## Justification

The detection work of 2026-12-05 added many alerts, and both misses since
were sources that no alert watched, not alerts that were wrong: Prometheus
deleted its own history (PRB-2026-12-14), and the running production-debug
image was never scanned (CHG-2026-12-15). An inventory test turns "is every
source watched?" from a review question into a CI failure.

## Design

`coverage.yml` lists 12 scrape jobs and 7 textfile writers, each with the
metric families it provides and the alert that watches it. The test fails
when:

1. a scrape job in `prometheus.yml`, or a script writing a `*.prom` file,
   is not in the inventory;
2. a rule reads a metric family no watched source provides (60 metric
   names parsed from the rules today; the parser has its own test);
3. a scrape job's watcher does not read `up{job="..."} == 0` or `absent()`
   of a series of that job;
4. a textfile watcher does not read the heartbeat's age (`time() - ...`,
   directly or through a recording rule) **and** `absent()` of the
   heartbeat;
5. an unwatched source (allowed only with a reason) is read by a rule.

Prometheus itself is watched from outside (`Watchdog` and the dead man's
switch); the test checks that route.

### What the test found on the repository as it was

| Source | Gap | Fix |
|---|---|---|
| `node` (the host's node-exporter) | No alert if it stops. It carries the host memory and disk alerts and **every** textfile metric | `HostNodeExporterDown`, ticket after 5 min |
| `kubernetes-cadvisor` | No alert if the node proxy path or the scrape identity fails alone | `KubernetesCadvisorDown`, ticket after 10 min |
| Workload node-loss drill | **Never run, so no metric, so `WorkloadRecoveryDrillOverdue` could never fire.** Open since the 2026-11-22 alert review | Each drill's overdue alert adds `or absent(<its heartbeat>)` |
| Etcd and Vault restore drills | Same shape: a removed textfile would silence them | As above |

The overdue alerts gain `for: 1h`, so that a Prometheus restart, before the
first scrape, does not raise a ticket. They fire days late, so an hour
costs nothing. Two promtool cases moved to samples at most 5 minutes apart,
which `for:` needs.

Left unwatched, with reasons in the inventory: `api-servers` (diagnostic,
read by no rule) and `blackbox` (its own metrics, read by no rule; its
failure removes every probe result, which the probe absence alerts report).

## Test plan

| # | Test | Pass when |
|---|---|---|
| C1 | `pytest` (all); promtool on every rule test file, `coverage.test.yml` included | All pass |
| C2 | Mutations: drop `absent()` from the workload alert; add a scrape job; add a rule reading `redis_up`; add a script writing a `.prom` file | Each fails the coverage test |
| C3 | Live expressions before the change | `up == 0` for `node` and `kubernetes-cadvisor`: none now, none at any 5-minute step over 7 days. `absent()` true only for `workload_node_loss` |
| C4 | After playbook 13 | Rules load `ok`. `HostNodeExporterDown` and `KubernetesCadvisorDown` inactive. About an hour later `WorkloadRecoveryDrillOverdue` fires `{drill="workload_node_loss"}` (ticket); `PlatformDrillOverdue` and `VaultRestoreDrillOverdue` stay inactive |

## The expected ticket

`WorkloadRecoveryDrillOverdue` is true: KPI 5 (workload recovery within 6
minutes of losing a worker) has no evidence. It clears when the drill runs
(`docs/runbooks/workload-recovery-drill.md`). The drill powers off a worker,
so when to run it is the owner's decision under the error budget policy; it
is not on the API path. Silencing the ticket is also the owner's decision.

## Backout

Revert and re-run playbook 13.

## Results (2026-12-16)

| # | Result |
|---|---|
| C1 | 304 pytest passed; promtool: all 7 files SUCCESS. CI green on #77 after two yamllint line-length fixes |
| C2 | Each mutation: 1 failed, 26 passed |
| C3 | As expected (above) |
| C4 | Playbook 13 `ok=41 changed=2 failed=0`; Prometheus restarted at about 15:11Z. All five rules `ok`; `HostNodeExporterDown`, `KubernetesCadvisorDown`, `PlatformDrillOverdue` and `VaultRestoreDrillOverdue` inactive; no target down. `WorkloadRecoveryDrillOverdue{drill="workload_node_loss"}` pending at 15:12:51Z, firing at 16:12:51Z, in Alertmanager at 16:12:53Z, routed to `ntfy-ticket`; `alertmanager_notifications_failed_total` unchanged (0). Alertmanager's counters are per integration, not per receiver, so delivery of this ticket to the phone is the owner's to confirm |
