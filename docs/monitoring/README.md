# Monitoring: SLO, RPO and RTO evidence

Prometheus, Alertmanager and Grafana run on the engineering host, outside the
cluster.
They measure what a client of the platform experiences and whether the
platform could be recovered.

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

| Service | Address (localhost only) |
|---|---|
| Grafana | http://127.0.0.1:3000 (user `admin`; password in `~/.local/share/kubernetes-in-finance/monitoring/secrets/grafana-admin-password`) |
| Prometheus | http://127.0.0.1:9090 |
| Alertmanager | http://127.0.0.1:9093 |

No sudo is required; the user must be in the `docker` group. The play
verifies that every scrape target is up, every rule loaded and Prometheus is
connected to Alertmanager. That includes the lab's Jenkins: start
`kif-jenkins-throwaway` before running the play. The production-debug job has
no targets between incidents, which is not a failure. It also installs the weekly restore drill as a
user systemd timer (`systemctl --user list-timers kif-restore-drill.timer`).

## Recovery KPIs

Chosen 2026-11-21 from common Kubernetes platform practice and this lab's
measured results. They are lab objectives, not production commitments. The
Grafana dashboard shows the same table with live values.

| # | KPI | Target | Measurement | Status |
|---|---|---|---|---|
| 1 | etcd RPO | ≤ 1 h | Age of the newest snapshot, continuous | Live; pages at 90 min |
| 2 | Backup success | 100% of attempts | Per-node outcome of every hourly backup | Live; ticket on any failure, or no attempt for 2 h |
| 3 | Restore drill freshness | Successful drill within 7 days | Weekly isolated restore drill (user timer, Sundays 03:00) | Live; ticket at 8 days |
| 4 | Control-plane failover RTO | LB 30 s; control-plane node 60 s | Game-day drills | Demonstrated 2026-11-21 (3.6 s, 5.3 s, no full outage) |
| 5 | Workload recovery | ≤ 6 min | Monthly node-loss drill: worker powered off, time until a 2-replica Deployment is back to full capacity ([runbook](../runbooks/workload-recovery-drill.md)) | **Measured once:** 351 s on 2026-12-23, 9 s inside ([results](../runbooks/workload-recovery-drill.md#results)); ticket if a run misses 6 min or the node-loss page does not fire |
| 6 | Control-plane node replacement | ≤ 30 min | — | **Defined, unmeasured** |
| 7 | Full cluster restore RTO | ≤ 2 h | Full-platform DR rehearsal ([DR plan, results](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29)) | **Demonstrated 2026-11-29:** API back 50 min, Vault 60 min after the destroy |
| 8 | API availability SLO | 99% of awake time over 30 days ([policy](../observability/error-budget-policy.md)) | `/readyz` through the VIP every 10 s; sleep, a 5-minute resume grace and declared maintenance not counted | Live; burn-rate alerts; budget exhausted 2026-11-30 (freeze) |
| 9 | Mean time to detect (full API outage) | ≤ 5 min | `promtool` test: fast-burn alert firing within 5 min of outage start | Tested in CI; delivery to ntfy verified (~35 s) |

KPIs 5 and 6 are listed so they are not mistaken for achieved ones. Each becomes
"demonstrated" only after a timed drill (KPI 7 was, in the 2026-11-29 DR).

MTTD is the time to a firing alert. Time to a phone notification adds
Alertmanager `group_wait` (30 s) and ntfy delivery.

## What is measured

| Objective | Measurement | Alerting |
|---|---|---|
| **API availability SLO**: 99% of awake time over 30 days, about 168 minutes of budget ([error budget policy](../observability/error-budget-policy.md)) | `/readyz` probed through the VIP every 10 s, with TLS verified against the cluster CA. Time asleep, the first 5 minutes after a resume, and declared maintenance are not counted | Burn rates on 280 awake hours: 2% of the budget in 1 h (1 h and 5 m) and 5% in 6 h (6 h and 30 m) page; 3-day erosion and an exhausted budget raise tickets |
| **RPO**: at most 1 h of etcd data loss | Age of the newest snapshot in the NFS backup store (`/srv/k8s-etcd-backups`), using file modification time | Page at 90 min; page if the store is empty; ticket if the collector stops reporting |
| **Backup success** | Per-node status file written by every backup attempt | Ticket if a node's last attempt failed, or it has not attempted for 2 h |
| **RTO evidence** | `scripts/drills/etcd-restore-drill.sh`: timed isolated restore of the newest snapshot, weekly | Ticket if the last drill failed or none ran in 8 days |
| **Alerting pipeline** | Alertmanager reachability and failed-delivery counter; an always-firing `Watchdog` heartbeat to an external dead man's switch ([CHG-2026-12-05](../changes/CHG-2026-12-05-dead-mans-switch.md), [CHG-2026-12-07](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)) | Ticket (visible in Grafana even when delivery is broken); the dead man's switch pages from outside the host if the heartbeat stops without a clean suspend |
| **Vault backups** | Textfile metrics written by every automatic backup run: last run, last success, newest copy on the USB disk ([runbook](../runbooks/vault-automatic-backups.md)) | Ticket if no backup for 13 h, if the job has gone silent (age unknown), or if the USB copy is older than 7 days |
| **Workload health** | kube-state-metrics in the cluster, scraped through the API server proxy: node Ready condition, container waiting/termination reasons, pod phase, controller replica counts, Jobs, PVCs | Page on a NotReady node or an OOM kill; ticket on crash loops, image pull or config errors, Pending pods or PVCs, controllers short of replicas, failed Jobs, or kube-state-metrics itself missing ([runbook](../runbooks/kubernetes-workloads.md)) |
| **production-debug incident sessions**: 99% of the AI's valid tool calls succeed, 99% within 2.5 s, over 30 days (production-debug `docs/SLO.md`) | The MCP pod's `metrics` container, discovered through the Kubernetes API and scraped through the API server proxy only while a session exists ([CHG-2026-12-05](../changes/CHG-2026-12-05-production-debug-slo.md)) | Page on a fast budget burn during an incident, or a session 15 minutes from its deadline; tickets for slow erosion, latency, rate limiting, a damaged log, or metrics down ([runbook](../runbooks/production-debug-incident-sessions.md)) |
| **CI**: the lab's Jenkins builds | Jenkins Prometheus plugin (job `jenkins`, `http://127.0.0.1:8080/prometheus/`), and kube-state-metrics for agent pods that failed to pull and are already gone ([CHG-2026-12-05-ci-detection](../changes/CHG-2026-12-05-ci-detection.md)) | Tickets: a job's latest build failed or was aborted, a short-lived pod failed to pull, or the Jenkins scrape is down ([runbook](../runbooks/ci-jenkins.md)) |

Each API server is also probed directly (bypassing HAProxy). That is
diagnostic, not part of the SLO.

Which alerts page and which raise a ticket is decided in
[ADR-006](../decisions/ADR-006-alerting-policy.md), which also lists every
alert. Alerts are reviewed every two weeks for actionability
([alert review](alert-review.md)); the first review found and fixed a false
page caused by the host suspending
([PRB-2026-11-22](../problems/PRB-2026-11-22-false-page-after-host-suspend.md),
[CHG-2026-11-22](../changes/CHG-2026-11-22-burn-rate-data-guard.md)).

Rules are unit-tested with `promtool test rules`
(`monitoring/prometheus/tests/*.test.yml`), including cases that must
*not* alert, such as a 4-second failover blip or a monitoring gap.
`tests/test_monitoring.py` fails if an alert has no firing test, no runbook
file, or a severity different from ADR-006.

## Recovery objectives

Set 2026-11-21 from measured game-day results, with headroom. They describe
this lab platform, not a commitment for production.

| Failure | Objective | Observed | Evidence |
|---|---|---|---|
| Data loss (any failure requiring etcd restore) | **RPO 1 h** | Newest snapshot age (continuous) | `EtcdBackupRPOAtRisk`, dashboard |
| One load balancer fails | **RTO 30 s** | 3.6 s (crash), 5.3 s (HAProxy failure) | [Game day](../gameday/2026-11-21-api-availability.md) E1, E2c |
| One control-plane node fails | **RTO 60 s** | No full outage; 16 s of partial failure | Game day E3 |
| Full cluster restore from snapshot | **RTO 2 h** (API), 3 h (Vault) | 50 min and 60 min in the 2026-11-29 DR | [DR results](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29) |
| Vault data loss | **RPO 6 h** (since 2026-12-07) | Age of the newest automatic backup (continuous) | `VaultBackupStale` (ticket at 13 h), `VaultBackupUnknown`; [CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md) |

The full-cluster RTO was left undefined until a full restore had been
timed; the 2026-11-29 DR timed it (KPI 7).

## What this does not claim

- **RTO is not measured continuously.** It is demonstrated by drills. The
  restore drill measures restoring a snapshot (1.9 s on 2026-11-21), which is
  one component of recovery, not a full cluster rebuild. Failover times
  observed in the [game day](../gameday/2026-11-21-api-availability.md) are
  lab measurements, not guarantees.
- **ntfy is not a paging system.** It has no escalation, acknowledgement or
  on-call rotation, and the public ntfy.sh service is best-effort. Anyone who
  learns the topic name can read the alerts and post fake ones.
- **Prometheus failing is detected from outside, slowly for now.** An
  external dead man's switch pages if the host's heartbeat stops without a
  clean suspend ([CHG-2026-12-05](../changes/CHG-2026-12-05-dead-mans-switch.md)).
  Its GitHub Actions checker runs only every 6 to 8.5 hours in practice;
  [CHG-2026-12-07](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)
  moves the check to healthchecks.io, which pages 35 minutes after the last
  heartbeat.
- **The 30-day SLO window began when monitoring was deployed** (2026-11-21).
  Until 30 days of data exist, the "30 d" figures cover a shorter period.
  The awake-time SLI was backfilled from then to 2026-11-30 04:37Z with the
  same rule ([CHG-2026-11-30](../changes/CHG-2026-11-30-realistic-error-budget.md)).
- **Single probe location.** The probe runs on the same host as the VMs, so it
  cannot distinguish a host network problem from a platform outage.
- **Host monitoring stops if the host does.** This is deliberate (see below)
  but is a single point of failure for observability.

## Alert delivery (ntfy)

Alertmanager routes `severity=page` alerts to the ntfy **page topic** at
**urgent** priority (repeats every 4 h) and `severity=ticket` alerts to a
separate **ticket topic** at **default** priority (repeats daily), so a page
does not arrive among tickets
([CHG-2026-12-28](../changes/CHG-2026-12-28-ticket-ntfy-topic.md)). The
external dead man's switch also uses the page topic. ntfy formats the payload with its built-in `alertmanager`
template. Two inhibit rules prevent duplicate pages.

Both topics are generated on first deploy and stored outside the repository in
`~/.local/share/kubernetes-in-finance/monitoring/secrets/` (`ntfy-topic` for
pages, `ntfy-ticket-topic` for tickets). The
Alertmanager configuration only references files (`url_file`), and a test
fails if a webhook URL is ever committed.

To receive alerts on a phone, install the ntfy app and subscribe on `ntfy.sh`
to `kif-<contents of ntfy-topic>` (pages) and
`kif-ticket-<contents of ntfy-ticket-topic>` (tickets). Name them and give
them different notification settings. Do not paste a topic anywhere public: it
is the credential.

Verify delivery end to end (injects a synthetic alert into Alertmanager and
confirms ntfy received it on the right topic only; it resolves after 2
minutes):

```bash
scripts/alerting/verify-delivery.sh page
scripts/alerting/verify-delivery.sh ticket
```

CI checks the configuration (`amtool check-config`) and the routing
(`monitoring/alertmanager/tests/routes.sh`), including that an alert with no
severity still reaches a receiver.

## Prometheus storage

Prometheus keeps **35 days** (`monitoring_retention_time`): the SLO and the
error budget need 30, the alert review 14. A size cap,
`monitoring_retention_size` (10 GB), guards the host disk; it must never be
the limit that is reached first. If it is, Prometheus deletes its oldest
data, the budget loses failures along with their counted hours, and it reads
better than it is ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)).

| Alert | Meaning | Do |
|---|---|---|
| `PrometheusStorageNearSizeCap` | Over 80% of the cap for an hour; nothing lost yet | Check the rate: `rate(prometheus_tsdb_storage_blocks_bytes[1d])` and the series count (`/api/v1/status/tsdb`). A new scrape target with many series is the usual cause. Drop what is not used (`metric_relabel_configs`), or raise the cap in `ansible/roles/monitoring/defaults/main.yml` (the test asks for twice the need) and re-run playbook 13 |
| `PrometheusDataDeletedBySize` | Oldest data deleted | As above, then: find the oldest retained time (`prometheus_tsdb_lowest_timestamp_seconds`); until 30 days after it, take the error budget state from the records, and say so in the error budget policy |


An availability SLO cannot be measured from inside the system it measures:
when the control plane fails, in-cluster Prometheus fails with it and cannot
record the outage. The availability probe should stay outside the cluster's
failure domain even after the rest of the stack moves in.

Today the workers also lack capacity (950 MiB each, 173–460 MiB free on
2026-11-21) and the cluster has no StorageClass, so in-cluster Prometheus
data would not persist.

## Coverage inventory

[`monitoring/prometheus/coverage.yml`](../../monitoring/prometheus/coverage.yml)
lists every source of a metric the rules read (each scrape job and each
script that writes a textfile metric) and the alert that fires when that
source goes quiet. `tests/test_monitoring_coverage.py` fails when:

- a scrape job or textfile writer is added without an inventory entry;
- a rule reads a metric family that no watched source provides;
- a scrape job's watcher does not read `up{job="..."} == 0`, or `absent()`
  of a series of that job;
- a textfile watcher does not read both the heartbeat's age and `absent()`
  of the heartbeat. Age alone never fires for a file that was never
  written: the workload node-loss drill had never run, and its overdue alert
  could not fire (found 2026-12-16).

A source may be left unwatched only with a written reason, and then no rule
may read it (today `api-servers` and `blackbox`). Prometheus itself is
watched from outside: `Watchdog` and the dead man's switch.

The inventory checks *what* is watched. Whether each watcher fires is
tested by promtool (`tests/coverage.test.yml` and the other rule tests).

## Migration path into the cluster

The configuration in `monitoring/` (scrape config, rules, rule tests,
dashboards) is deployment-independent.

1. **Add worker memory, safely.** Implemented: `memory` in
   `terraform/main.tf` is now the running size, resized in place by
   `terraform_data.node_memory` (`scripts/multipass-node.sh resize`: drain,
   stop, resize, start, wait Ready, uncordon; one worker at a time; refuses
   control-plane nodes and insufficient host memory). Only `launch_memory`
   is part of the VM's identity. Workers: 1 GiB at launch, 1.5 GiB running.
2. **Add persistent storage** (for example a local-path provisioner) so
   Prometheus data survives pod restarts.
3. **Deploy Prometheus and Grafana in-cluster** from the same rules and
   dashboards (for example as ConfigMaps for a Helm-based stack), and add
   a node-exporter DaemonSet. kube-state-metrics already runs in-cluster;
   only its scrape path changes.
4. **Keep the external probe.** Retain the blackbox probe of the VIP on the
   host (or another external location) as the SLO's source of truth.
