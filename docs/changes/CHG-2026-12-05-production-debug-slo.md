# CHG-2026-12-05: monitor production-debug incident sessions against their SLOs

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | production-debug `docs/SLO.md` and its 2026-12-04 rehearsal postmortem (action item 2); [ADR-006](../decisions/ADR-006-alerting-policy.md); [ADR-008](../decisions/ADR-008-network-policy.md) |
| Configuration items | Host Prometheus (`monitoring/prometheus/prometheus.yml`, `rules/production-debug.yml`); Cilium policy `debug-system/production-debug-mcp-metrics-from-api` |
| Implemented by | Ansible `13-monitoring.yml` (role `monitoring`, unchanged) for Prometheus; `kubectl apply -k kubernetes/network-policy`, then Flux, for the policy |
| Risk | Low. Prometheus restarts once (about 10 s without scrapes). The Cilium policy adds one ingress allow (API server and remote-node, one port) to one pod label set; it removes nothing. |
| Error budget at approval | **Exhausted**, −100.9 min, 101.5 counted hours (2026-12-05 02:44Z). Allowed under freeze exception 3: host Prometheus is off the API path; the Cilium policy adds one ingress allow to one pod label set in `debug-system`, not cluster-wide, and is undone by deleting it. Recorded retroactively on 2026-12-05 |
| Status | **Implemented 2026-12-05 02:44–03:03 UTC** (approved by the operator in session, including the remote-node decision) |

## Justification

production-debug incident sessions give an AI read-only tools during an
incident. Nothing measured whether those tools worked, and nothing warned
the operator before a session's deadline deleted its record. The 2026-12-04
rehearsal postmortem in production-debug makes this action item 2.

## Implementation

1. **Network:** a CiliumNetworkPolicy lets the API server reach pods
   labelled `app.kubernetes.io/name=production-debug,
   app.kubernetes.io/component=mcp` in `debug-system`, on TCP 9464 only.
   It is the first ingress allow in `debug-system`.
   - **First attempt:** the rule allowed only `kube-apiserver`. Live, the
     scrape timed out. `cilium-dbg monitor` showed the drops as
     `remote-node -> 9464`: the API server's traffic to a pod on another
     node arrives from that node's Cilium router address.
   - **Options:**
     - allow `remote-node` to that port, a guardrail exception;
     - enable Cilium node-selector labels and allow control-plane nodes
       only, which restarts every agent;
     - drop the scrape.
   - **Decision (operator, 2026-12-05):** allow `kube-apiserver` and
     `remote-node`, to port 9464 of that pod only.
   - **Residual risk:** node-level processes on any node can read the
     metrics: counters, tool names and the incident ID, no secrets. Such
     processes are already privileged on their node.
   - ADR-008 and `tests/test_network_policy.py` name it as the single
     exception, limited to that policy, direction and port.
2. **Scrape:** Prometheus job `production-debug-mcp` discovers the MCP pod
   through the Kubernetes API, and scrapes it through the API server's pod
   proxy with the existing client certificate. It has no targets between
   incidents.
3. **Rules:** `rules/production-debug.yml` is a copy of production-debug's
   rules, with the runbook annotations pointed at
   [`docs/runbooks/production-debug-incident-sessions.md`](../runbooks/production-debug-incident-sessions.md).
   It holds 22 recording rules and 8 alerts; two of the alerts page, as listed
   in the ADR-006 inventory.
4. **Tests:** `monitoring/prometheus/tests/production-debug.test.yml` (a copy of
   production-debug's, which runs in CI). The ADR-006 test that every alert
   has a firing test now reads every file in `tests/`.

## Verification

- `promtool check config` and `test rules` pass on both test files; the
  repository's tests pass (167).
- Live, during a production-debug session on a 0.4.0 image:
  - the `production-debug-mcp` target is up;
  - tool calls appear in `production_debug_tool_calls_total`;
  - the SLI recording rules return values;
  - after `close`, the target disappears without alerting.

## Implementation record (2026-12-05, UTC)

| Time | Step |
|---|---|
| 02:44:33 | Cilium policy created (`kube-apiserver` only) |
| 02:44:57 | `13-monitoring.yml`: `ok=24 changed=2 failed=0`. Prometheus restarted; 8 production-debug alerts loaded, no rule errors; the job had no targets |
| 02:45:40 | Session `SIM-20261205-01` (image `production-debug:0.4.0-rc1`): the scrape timed out. `cilium-dbg monitor` on `tf-ha-worker1` showed `remote-node -> 10.244.3.139:9464` drops. Metrics were verified from inside the pod instead: 10 calls, outcomes correct. `ProductionDebugMetricsDown` went pending, as designed, and cleared after `close` |
| ~02:58 | Policy updated: `kube-apiserver` and `remote-node`, port 9464 (generation 2) |
| 03:00:37 | Session `SIM-20261205-02`: the target is up. 21 real calls: 17 `ok`, 4 `target_failed`, 0 bad. p99 245 ms. SLI rules: error ratio 0, both budgets at 1.0. Deadline gauge: 118.8 minutes |
| 03:02:45 | After `close`: the target is gone within 10 s, and no production-debug alerts are pending or firing |

## Post-implementation verification (2026-12-05, UTC)

| Time | Check |
|---|---|
| 03:39 | Merged (PR #33); Flux and `13-monitoring.yml` re-applied from `main`. Live state matches the repository |
| 04:36 | Session `SIM-20261205-05` on the released production-debug 0.4.1 image. All 10 calls were made before Prometheus first scraped the pod, and the SLIs counted them all (0.4.0 missed them; fixed in 0.4.1) |
| 04:38:03 | **Page test.** Session `SIM-20261205-06` opened with a 16-minute TTL |
| 04:39:23 | `ProductionDebugSessionNearDeadline` firing: "ends in 14m 37s" |
| 04:39:53 | Alertmanager sent it to `ntfy-page` (`group_wait` 30 s); 0 failed notifications |
| 04:40:06 | Session closed, as the runbook says; the alert resolved at 04:40:56 |

## Rollback

Revert the merge and re-run `13-monitoring.yml`; delete the Cilium policy
(`kubectl delete cnp -n debug-system production-debug-mcp-metrics-from-api`).
Sessions keep working without it: only their metrics stop.
