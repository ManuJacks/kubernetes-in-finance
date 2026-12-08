# CHG-2026-12-07: overdue detection actions

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [PRB-2026-11-22-hypervisor-single-point-of-failure](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md) action 5; [PRB-2026-11-22-node-memory-exhaustion](../problems/PRB-2026-11-22-node-memory-exhaustion.md) actions 5 and 6; [PRB-2026-11-22-false-page-after-host-suspend](../problems/PRB-2026-11-22-false-page-after-host-suspend.md) action 5. All four were due 2026-12-06 and found overdue in the 2026-12-07 document review |
| Configuration items | Prometheus rules (`hypervisor.yml` new; `resource-limits.yml`, `kubernetes-workloads.yml`, `api-availability-slo.yml`) and scrape job `cluster-nodes`; Alertmanager inhibit; Grafana `platform-reliability`; role `monitoring` (user timer `kif-host-units`); new role `node-exporter` and playbook `20-node-exporter.yml` (workers); [ADR-006](../decisions/ADR-006-alerting-policy.md) |
| Implemented by | The platform owner: `20-node-exporter.yml` (sudo on the workers, which Ansible already has), then `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus and Alertmanager restart once (about 10 s). A 15 MiB service on each worker, capped at 48 MiB. Nothing on the API path changes. Alert noise is the main risk; see Expected effect |
| Error budget at approval | **Exhausted**, −91.5 min (2026-12-07 20:25Z), 117.2 counted hours. Allowed under freeze exception 3: host monitoring and the workers, off the API path; undone in one step (revert and re-run both playbooks; `systemctl disable --now node-exporter` on the workers) |
| Requested by | Platform owner, 2026-12-07 ("go A and B"); prepared by Claude |
| Status | **Built and tested in CI. Not applied.** Owner steps below |

## Justification

Four detection actions from the 2026-11-22 problem records were due on
2026-12-06 and had not been started. Each is a gap that an incident already
showed:

| Action | The gap |
|---|---|
| Hypervisor, 5: alert on multipassd failing | On 2026-11-22 multipassd crashed and took every cross-zone path down. The API pages said *what* failed, nothing said *why*, and the cause was found by hand |
| Node memory, 5: memory from the node's own view | Worker2 ran for over a day with ~120 MiB available while cAdvisor's root-cgroup working set read 54%: tmpfs and page cache are not counted the same way. No memory alert could have fired |
| Node memory, 6: settling period for symptom tickets | The node-loss inhibit hides symptom tickets only while the node page fires. When the node recovered, tickets for pods still restarting on it arrived at once |
| False page, 5: SLO coverage next to availability | The availability figure does not say how much of the month it is based on. On a host that sleeps most nights, that is most of the month |

## Design

**1. multipassd state (hypervisor 5).** A small script
(`monitoring/collectors/host-units-metrics.sh`) writes
`kif_host_unit_active{unit="snap.multipass.multipassd.service"}` to
node-exporter's textfile directory every 30 seconds, from a user timer
(`kif-host-units.timer`). `MultipassdDown` raises a ticket after 1 minute,
so within 2 minutes of the daemon stopping, as the action asked.
`HostUnitStateUnknown` (ticket) catches the collector itself going quiet.

- *Why not node-exporter's systemd collector:* tried on the host on
  2026-12-07. Docker's AppArmor profile blocks the container's D-Bus
  connection (`An AppArmor policy prevents this sender from sending this
  message`). Running that container unconfined, when it mounts `/` and
  shares the host's PID namespace, costs more than a 30-line script.
- *Why a ticket, not a page (ADR-006):* the daemon is a cause. If the VMs
  lost their network with it, the API burn-rate and node pages already
  fire, and this ticket names the cause next to them. If they kept running,
  nothing is affected yet. A page would duplicate the first case and be
  non-actionable at night in the second.

**2. Node memory from the node (node memory 5).** node-exporter runs on the
workers as a systemd service (`roles/node-exporter`, release binary with a
pinned SHA-256, its own user, `MemoryMax=48M`), listening on the node's own
zone address. Prometheus scrapes it as job `cluster-nodes`. The existing
`NodeMemoryPressureWarning` (ticket, > 85%) and `NodeMemoryPressureCritical`
(page, > 95%) already read `node_memory_MemAvailable_bytes` without a job
filter, so they now see the workers' MemAvailable, which counts tmpfs as
used. No new memory alert is needed.

- For a node with node-exporter, the cAdvisor branch of the memory, CPU and
  disk alerts is dropped (`unless on (instance)`), so one problem raises one
  alert, from the better view. Control planes keep cAdvisor until they get
  node-exporter.
- `ClusterNodeExporterDown` (ticket) catches a worker falling back to
  cAdvisor. It is added to the node-loss inhibit: a NotReady node already
  pages.
- *Workers only:* the control-plane VMs are on the API path, which the
  freeze closes. A later change adds them to the playbook and the scrape job
  together; `tests/test_detection_actions.py` fails if the two differ.
- *Exposure:* port 9100 on the workers' zone addresses. Host metrics, no
  secrets. Tenant namespaces are default-deny, so tenant pods cannot reach
  it; `kube-system` can, as it can already reach the kubelet.

**3. Settling period (node memory 6).** A recording rule,
`cluster:nodes_not_ready_within_15m:count`, exists while any node was
NotReady in the last 15 minutes. The four symptom tickets the node-loss
inhibit covers (`KubePodStuckPending`, `KubeDeploymentReplicasUnavailable`,
`KubeStatefulSetReplicasUnavailable`, `KubeDaemonSetPodsUnavailable`) add
`unless on () ...`, so their `for` starts only when it ends. Unlike the
inhibit, this is testable with promtool. A real failure outlasting a node
outage is reported 25 minutes after recovery instead of at once.

**4. Coverage (false page 5).** `sli:api_availability:coverage_30d` is the
share of the 30 days the SLI measured: counted hours / 720. Grafana shows it
as **Measured (30 d)** next to the availability. On 2026-12-07 it is about
16% (117 of 720 hours): the 99% objective is about a sixth of the month.

## Expected effect on alerts

- 3 new alerts, all tickets: 63 in all (15 pages, 47 tickets, 1 heartbeat).
- The workers' memory alerts now use MemAvailable. At 20:20Z on 2026-12-07
  the workers had 37% and 49% available (thresholds: 15% and 5%), so none
  fire on apply.
- The workers' CPU and disk alerts move from cAdvisor to node-exporter.
  Thresholds are unchanged; values may differ slightly (node-exporter counts
  all CPU modes but idle; cAdvisor counts the root cgroup).

## Implementation (owner)

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/20-node-exporter.yml
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

Playbook 20 runs one worker at a time and fails on a worker whose
node-exporter does not return `node_memory_MemAvailable_bytes`.

## Test plan

| # | Test | Pass when |
|---|---|---|
| D1 | CI: `promtool test rules` with `detection-actions.test.yml`, and `rules.test.yml`, whose Pending-pod case is split from its node outage (it now stays quiet during one) (multipassd ticket within 2 minutes; collector stale; worker2's 2026-11-22 memory replayed, which the old rule missed; one alert per node; settling period replayed on the same timeline, quiet at 26 and 45 minutes, firing at 51; coverage over a 2-hour sleep). `tests/test_detection_actions.py`. The settling and memory tests were checked to fail against the old rules | CI green |
| D2 | After step 2: `up{job="cluster-nodes"}` | 1 for both workers |
| D3 | After step 3: `kif_host_unit_active{unit="snap.multipass.multipassd.service"}`; `systemctl --user list-timers kif-host-units.timer` | 1; the timer is listed with a next run under 30 s away |
| D4 | One hour after step 3: firing alerts | No new alert; `ClusterNodeExporterDown` and `HostUnitStateUnknown` inactive |
| D5 | Grafana, Platform reliability | **Measured (30 d)** shows about 16% next to the availability |
| D6 | Not tested live, on purpose: stopping multipassd (its stop path is what crashed on 2026-11-22, and it is on the API path) and filling tmpfs on a worker (the incident itself, on 1.5 GiB nodes, during a freeze). The promtool replays in D1 cover the rules; D2 and D3 show the inputs exist | |

## Backout

Revert this change and re-run `13-monitoring.yml`; on each worker
`sudo systemctl disable --now node-exporter`. The alerts return to the
cAdvisor-only view.
