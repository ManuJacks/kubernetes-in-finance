# ADR-006: Alerting policy: what pages, what raises a ticket

- **Status:** Accepted 2026-11-30 by the platform owner (proposed 2026-11-22; in use since, its inventory enforced by `tests/test_monitoring.py`)
- **Date:** 2026-11-22

## Context

The platform has 63 alerts (15 pages, 47 tickets and the `Watchdog` heartbeat; count on 2026-12-07 after [CHG-2026-12-07-overdue-detection-actions](../changes/CHG-2026-12-07-overdue-detection-actions.md), inventory below; 41 on 2026-11-30) across the API SLO, etcd backups, recovery drills,
the alerting pipeline, node resources and (since kube-state-metrics) workload
state. They reach one person through ntfy: `page` at urgent priority,
repeating every 4 hours; `ticket` at default priority, repeating daily, on
its own topic since
[CHG-2026-12-28](../changes/CHG-2026-12-28-ticket-ntfy-topic.md).

Without a written policy, severity drifts towards "everything pages", and
pages that are not actionable teach the on-call person to ignore them. The
first alert review (2026-11-22) found exactly that risk: an API SLO page
caused by the monitoring host waking from suspend, not by the platform.

## Decision

### 1. A page means a human must act now

An alert pages only if it meets at least one of these:

1. **Users are affected now, or the error budget is burning fast.** SLO
   burn-rate alerts (symptoms), not their causes.
2. **Data loss or unrecoverable state is imminent.** RPO breached, an empty
   backup store, a disk or node memory about to run out.
3. **Redundancy is gone.** A lost node: the next failure is an outage.
4. **Resource exhaustion has started.** An OOM kill (see 2).

Everything else is a **ticket**: needs a human within a working day.

Page and ticket describe how urgently an *alert* needs a human. They are
not incident severity: a responder opens an incident (INC) only if there is
impact, and derives its Sev 1–5 from impact × urgency (production-debug
`docs/procedures/SEVERITY_MATRIX.md`). A page can lead to no incident (a
false page, recorded as a Problem) and a ticket can lead to a Sev 3.
Causes whose symptoms already page (a crash-looping pod behind a healthy
SLO), degraded-but-redundant states, and blind spots in monitoring itself
(the alert that the alerts cannot work) are tickets.

### 2. OOM kills page

Workers have about 950 MiB each and container memory limits are
overcommitted (131% on `tf-ha-worker1` on 2026-11-22). An OOM kill is the
first visible sign that memory is exhausted; the next steps are node memory
pressure, kubelet evictions and a NotReady node. On this platform, resource
problems are investigated immediately, so `KubeContainerOOMKilled` pages.

*Alternative considered:* a ticket, as for other single-container failures.
Rejected: by the time a daily ticket is read, the node may be evicting pods.

*Cost:* an OOM in an unimportant workload also pages. The alert review
(section 6) counts these. If OOM pages turn out mostly non-actionable, scope
the page to platform namespaces and make the rest tickets.

### 3. Every alert is tested and has a runbook

- A `promtool` test proves it fires, and where a false positive is plausible
  (failover blips, old OOMs, short crash loops, scrape gaps), a test proves
  it does **not**.
- A `runbook` annotation points at a document that exists.
- `for` durations are longer than known transients: the 5.3 s load-balancer
  failover measured on 2026-11-21 does not page.

`tests/test_monitoring.py` enforces all three, and that this ADR's inventory
matches the rules.

### 4. Insufficient data must not page

An alert computed from a nearly empty window measures the monitoring, not the
platform. Burn-rate pages require each long window to contain at least half
its expected samples. The trade-off: after Prometheus itself has a gap (host
suspend), fast-burn paging resumes once 30 minutes of probe data exist.
A full outage in that window is still visible on the dashboard and pages
within 30 minutes.

Monitoring blind spots get their own tickets instead
(`ApiAvailabilityProbeAbsent`, `KubeStateMetricsDown`,
`EtcdBackupCollectorStale`).

### 5. One failure, one page

Alertmanager inhibit rules suppress alerts that a firing page already
explains:

| While firing | Suppressed |
|---|---|
| `ApiAvailabilityFastBurn` | `ApiAvailabilitySlowBurn` |
| `EtcdBackupMissing` | `EtcdBackupRPOAtRisk` |
| `KubeNodeNotReady` | `KubePodStuckPending`, `KubeDeploymentReplicasUnavailable`, `KubeStatefulSetReplicasUnavailable`, `KubeDaemonSetPodsUnavailable`, `ClusterNodeExporterDown` |

The node-loss rule is cluster-wide because those alerts have no node label.
An unrelated controller failure during a node outage stays hidden until the
node recovers.

**Settling period.** The inhibit ends when the node page resolves, but pods
on the recovered node take minutes to restart, and their tickets used to
arrive then (PRB-2026-11-22-node-memory, action 6). The four symptom tickets
now also stay quiet for 15 minutes after any node was NotReady
(`cluster:nodes_not_ready_within_15m:count`), and their `for` starts only
after that. A real controller failure outlasting a node outage is reported
25 minutes after recovery instead of at once.

**One view per node.** Memory, CPU and disk alerts use node-exporter where
it runs and fall back to cAdvisor elsewhere, so one problem raises one
alert.

### 6. Alerts are reviewed every two weeks

`scripts/alerting/alert_review.py` lists what fired. Every page is classified
actionable or not; each non-actionable page leads to a change (threshold,
severity, inhibit, or deletion) recorded in the review. Process:
[alert review](../monitoring/alert-review.md).

## Alert inventory

| Alert | Severity | Why this severity |
|---|---|---|
| `ApiAvailabilityFastBurn` | page | Users affected: 2% of the 30-day budget per hour |
| `ApiAvailabilitySlowBurn` | page | Users affected: 5% of the budget in 6 hours |
| `ApiAvailabilityBudgetErosion` | ticket | Slow erosion over 3 days; no immediate harm |
| `ApiAvailabilityBudgetExhausted` | ticket | A decision, not an emergency: the [error budget policy](../observability/error-budget-policy.md)'s freeze applies |
| `ApiAvailabilityBurnNeedsRecord` | ticket | Over 30 minutes lost in 24 hours: the error budget policy requires a record ([INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md) had none for four days) |
| `ApiAvailabilityProbeAbsent` | ticket | Monitoring blind spot |
| `EtcdBackupRPOAtRisk` | page | Data-loss objective already breached (only while the collector is fresh) |
| `EtcdBackupRPOUnknown` | page | Collector silent 90 minutes: whether the data-loss objective holds is unknown ([INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)) |
| `EtcdBackupMissing` | page | No restore possible |
| `EtcdBackupFailed` | ticket | One failed attempt; the next is within an hour and RPO still holds |
| `EtcdBackupNodeStale` | ticket | Other nodes still back up |
| `EtcdBackupCollectorStale` | ticket | Monitoring blind spot |
| `PlatformDrillFailed` | ticket | Recovery evidence, not a live failure |
| `PlatformDrillOverdue` | ticket | Recovery evidence is stale (weekly drills, 8 days), or the drill has never recorded a run |
| `VaultRestoreDrillOverdue` | ticket | Vault recovery evidence is stale (monthly drill, 35 days), or the drill has never recorded a run |
| `WorkloadRecoveryDrillFailed` | ticket | Recovery evidence, not a live failure |
| `WorkloadRecoveryObjectiveMissed` | ticket | Recovery evidence, not a live failure |
| `NodeLossAlertNotVerified` | ticket | A page may be broken, but nothing is failing now |
| `WorkloadRecoveryDrillOverdue` | ticket | Recovery evidence is stale (monthly drill, 35 days), or the drill has never recorded a run |
| `AlertmanagerDown` | ticket | Cannot page about itself; visible in Grafana. The external dead man's switch pages for it from outside |
| `Watchdog` | heartbeat | Always firing; routed only to the dead man's switch: healthchecks.io ([CHG-2026-12-07-dead-mans-switch-healthchecks](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)) and the ntfy heartbeat topic of the GitHub backstop ([CHG-2026-12-05-dead-mans-switch](../changes/CHG-2026-12-05-dead-mans-switch.md)); never to a person |
| `AlertNotificationsFailing` | ticket | Delivery degraded; visible in Grafana |
| `PrometheusStorageNearSizeCap` | ticket | Over 80% of the size cap for an hour: nothing lost yet, a day to raise the cap ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)) |
| `PrometheusDataDeletedBySize` | ticket | History was deleted: the error budget may read better than it is. Nothing is failing now ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)) |
| `MultipassdDown` | ticket | The hypervisor daemon is down. If the VMs went with it, the API and node pages already fire; if not, nothing is affected yet, but no VM can be managed (a cause, not a symptom) |
| `HostUnitStateUnknown` | ticket | Monitoring blind spot |
| `KubeStateMetricsDown` | ticket | Monitoring blind spot |
| `KubeNodeNotReady` | page | Redundancy gone; the next failure is an outage |
| `KubeContainerOOMKilled` | page | Resource exhaustion has started (section 2) |
| `KubePodCrashLooping` | ticket | Cause; user impact pages through the SLO |
| `KubeContainerImagePullFailing` | ticket | Usually a bad deploy; the old ReplicaSet keeps serving |
| `KubeContainerConfigError` | ticket | Usually a bad deploy; the old ReplicaSet keeps serving |
| `KubePodStuckPending` | ticket | Capacity or scheduling; not user-facing yet |
| `KubeDeploymentReplicasUnavailable` | ticket | Degraded but serving |
| `KubeStatefulSetReplicasUnavailable` | ticket | Degraded but serving |
| `KubeDaemonSetPodsUnavailable` | ticket | One node affected; urgent for Cilium (runbook) |
| `KubeJobFailed` | ticket | Batch work; retry is not time-critical |
| `KubePersistentVolumeClaimPending` | ticket | No StorageClass yet; expected until one exists |
| `TenantQuotaNearlyFull` | ticket | A tenant's next deploy may be rejected; not urgent until it is ([ADR-010](ADR-010-golden-path-onboarding.md)) |
| `NodeMemoryPressureWarning` | ticket | Headroom shrinking. Cluster nodes at 85%, the host at 92% ([CHG-2026-12-30](../changes/CHG-2026-12-30-host-memory-ticket.md)) |
| `NodeMemoryPressureCritical` | page | OOM evictions imminent |
| `ClusterNodeExporterDown` | ticket | Monitoring blind spot: that node's memory alerts fall back to cAdvisor, which misses tmpfs |
| `HostNodeExporterDown` | ticket | Monitoring blind spot: host memory and disk alerts and every textfile metric. Nothing is failing yet ([coverage inventory](../../monitoring/prometheus/coverage.yml)) |
| `KubernetesCadvisorDown` | ticket | Monitoring blind spot: container resource alerts for that node. An API outage pages on its own |
| `HostMemoryHeadroomLow` | ticket | The host's memory reserve is spent; nothing fails yet ([capacity model](../architecture/capacity-model.md)) |
| `HostMemoryExhaustionPredicted` | page | Host memory and swap run out within the hour; the VMs are the next to go (INC-2026-12-01) |
| `NodeCpuHighUtilizationWarning` | ticket | Headroom shrinking |
| `NodeCpuSaturatedCritical` | page | Control-plane starvation risk |
| `NodeDiskSpaceLow` | ticket | Headroom shrinking (under 20% free) |
| `NodeDiskSpaceFullWithin24h` | ticket | Full within a day at the current rate; a day to find the cause ([CHG-2026-12-23](../changes/CHG-2026-12-23-disk-alerts-wake-grace.md)) |
| `NodeDiskSpaceCritical` | page | Disk exhaustion imminent; etcd and kubelet stop |
| `VaultSealed` | page | Every workload login and secret read fails until a human unseals |
| `VaultUnavailable` | page | Same impact as sealed; the cause differs |
| `VaultProbeAbsent` | ticket | Monitoring gap, no impact yet |
| `VaultCertificateExpiringSoon` | ticket | Two weeks to rotate; impact only at expiry |
| `CertificateExpiringSoon` | ticket | A Kubernetes certificate or kubeconfig expires within 30 days: a month to renew in a planned change ([certificate renewal](../runbooks/certificate-renewal.md)) |
| `CertificateExpiryImminent` | page | Under 7 days to an outage that is certain at expiry and much harder to repair afterwards (an expired API server or etcd certificate stops the control plane); reached only if the 30-day ticket went unanswered for three weeks |
| `CertificateExpiryUnknown` | ticket | Monitoring blind spot: expiry dates not read for 2 days |
| `VaultBackupStale` | ticket | No automatic backup for 13 hours: the data is still live, and the usual cause (a sealed Vault) already pages ([ADR-009](ADR-009-vault-availability.md)) |
| `VaultBackupUnknown` | ticket | The backup job is silent, so the backup's age is unknown (the [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md) lesson) |
| `VaultBackupNotOnUsb` | ticket | Backups only on the host's own disk for 7 days; the fix is to plug the USB disk in |
| `ProductionDebugToolCallsFailing` | page | The incident responder's AI tools are failing now: budget burning at 14.4x ([CHG-2026-12-05](../changes/CHG-2026-12-05-production-debug-slo.md)) |
| `ProductionDebugSessionNearDeadline` | page | Data loss imminent: the incident session's record is deleted at its deadline unless closed |
| `ProductionDebugToolCallsErodingBudget` | ticket | Slow erosion; the session still works |
| `ProductionDebugToolCallsSlow` | ticket | Degraded but answering |
| `ProductionDebugErrorBudgetExhausted` | ticket | A decision, not an emergency: production-debug's error budget policy applies |
| `ProductionDebugAIRateLimited` | ticket | The limit is already protecting the cluster; a human should look at the AI's loop |
| `ProductionDebugMetricsDown` | ticket | Monitoring blind spot |
| `ProductionDebugLogDamaged` | ticket | Evidence quality; nothing is failing now |
| `CIBuildFailing` | ticket | Engineers are blocked, but production keeps serving; the notification still reaches the phone ([CHG-2026-12-05-ci-detection](../changes/CHG-2026-12-05-ci-detection.md)) |
| `KubeShortLivedPodImagePullFailed` | ticket | The cause behind a failing CI build or Job; same urgency as the build |
| `JenkinsMetricsDown` | ticket | Monitoring blind spot |

## Consequences

- Five pages can reach the phone from workload and resource state, in
  addition to the SLO and RPO pages. The review measures whether that is
  sustainable for one person.
- New alerts cannot merge without a test, a runbook and an inventory entry.
- **CI detection gap, found and closed on 2026-12-05.** Nothing alerted on
  failing CI builds: `KubeContainerImagePullFailing` cannot see Jenkins
  agent pods, which live about a minute. `CIBuildFailing` (build results,
  through the Jenkins Prometheus plugin) and `KubeShortLivedPodImagePullFailed`
  now cover it
  ([CHG-2026-12-05-ci-detection](../changes/CHG-2026-12-05-ci-detection.md)).
  Both are tickets: CI being down blocks engineers but does not stop
  production serving.
- `ntfy` remains best-effort, with no escalation or acknowledgement
  ([monitoring](../monitoring/README.md)); this policy decides what is
  urgent, not how reliably it is delivered.
