# production-debug incident sessions runbook

Alerts for production-debug incident sessions on this platform: the AI's
MCP server, and the session's deadline. What each alert means, the SLOs and
the error budget policy are defined in production-debug's
[`docs/SLO.md`](https://github.com/ManuJacks/production-debug/blob/main/docs/SLO.md).
This runbook adds the checks specific to this platform.

- **Change record:** [CHG-2026-12-05-production-debug-slo](../changes/CHG-2026-12-05-production-debug-slo.md)
- **Rules:** `monitoring/prometheus/rules/production-debug.yml`, a copy of production-debug's.
- **Severities:** [ADR-006](../decisions/ADR-006-alerting-policy.md) alert inventory.

## How the metrics reach Prometheus

```text
host Prometheus (job production-debug-mcp)
  -> https://10.97.3.100:6443/api/v1/namespaces/debug-system/pods/prod-debug-mcp:9464/proxy/metrics
  -> API server -> MCP pod, container "metrics", port 9464
```

- **Discovery:** Prometheus finds the pod through the Kubernetes API (`kubernetes_sd_configs`, role pod, label `app.kubernetes.io/component=mcp` in `debug-system`). Between incidents the job has no targets. That is normal, not an error.
- **Network:** the hop from the API server to the pod is allowed by `debug-system/production-debug-mcp-metrics-from-api` (Cilium). It is the only ingress allow in `debug-system` ([ADR-008](../decisions/ADR-008-network-policy.md)). The traffic arrives as `remote-node`, from the control planes' Cilium router addresses, so a drop shows up in `cilium-dbg monitor --type drop` on the pod's node as `remote-node -> …:9464`.

```bash
export KUBECONFIG=~/.kube/kubernetes-in-finance.conf
# Is a session open, and is its metrics container ready?
kubectl get pod -n debug-system prod-debug-mcp -o wide
# The scrape path, as Prometheus uses it:
kubectl get --raw /api/v1/namespaces/debug-system/pods/prod-debug-mcp:9464/proxy/metrics | head
# What Prometheus sees:
curl -s 'http://127.0.0.1:9090/api/v1/targets?scrapePool=production-debug-mcp' |
  jq '.data.activeTargets[] | {instance: .labels.instance, health, lastError}'
```

## ProductionDebugToolCallsFailing (page)

The AI's tools are failing during an incident. Diagnose from the operator
console without waiting for the AI. Then:

1. Find the failing outcome: `kubectl logs -n debug-system prod-debug-mcp -c mcp | jq -r 'select(.event=="tool_call" and (.outcome|test("timeout|error|exception"))) | [.ts, .tool, .outcome, .result.error] | @tsv'`
2. **`timeout` on every Kubernetes tool:** check API health (`ApiAvailability*` alerts) and the `production-debug-to-api` policy.
3. **`timeout` on the registry or Jenkins probes:** check the lab egress policy (`mcp-egress` in production-debug's lab overlay) and the host services.

## ProductionDebugSessionNearDeadline (page)

The session's pods are deleted at the deadline, and its record with them.
Close it now (production-debug runbook §14, Phase F):

```bash
cd ~/Code/production-debug
scripts/incident-session.sh close --out ~/Documents/production-debug-launch/evidence
```

If the incident is still open, start a new session for the same incident
after closing.

Tested end to end on 2026-12-05: firing 80 s after the session entered its
last 15 minutes, delivered to ntfy 30 s later, resolved 50 s after `close`.

## ProductionDebugToolCallsErodingBudget, ProductionDebugToolCallsSlow (ticket)

Look for a pattern over the last day: one tool, one target, or the API
server's latency (Grafana). Record what you find in a Problem if it repeats.

## ProductionDebugErrorBudgetExhausted (ticket)

production-debug's error budget policy applies: reliability work before
features, a field report per cause, and a review of whether the SLI
measures the right thing.

## ProductionDebugAIRateLimited (ticket)

The AI made more than 60 tool calls in a minute. Look at its recent calls
in the operator console's MCP log pane; it is usually retrying a failing
call. Redirect it, or stop the client.

## ProductionDebugMetricsDown (ticket)

A session exists but its metrics cannot be scraped. Run the three checks in
[How the metrics reach Prometheus](#how-the-metrics-reach-prometheus).

| `lastError` | Cause |
|---|---|
| `connection refused` / `i/o timeout` | The Cilium allow is missing or does not match the pod's labels |
| `404` | The image is older than production-debug 0.4.0: no `metrics` container |
| `403` | Prometheus's ServiceAccount (`kif-monitoring/prometheus-scraper`) lost access to the pod proxy: re-run playbook 13, which re-applies its Role in `debug-system` |

The incident itself is unaffected.

## ProductionDebugLogDamaged (ticket)

The debug log holds lines that are not JSON records. The log is evidence:
note the time in the incident record, and after `close` inspect the
bundle's `payload/mcp/debug.log`.
