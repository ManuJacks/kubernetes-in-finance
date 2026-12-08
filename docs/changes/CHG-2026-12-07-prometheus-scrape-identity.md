# CHG-2026-12-07: Prometheus reads the cluster with its own least-privilege identity

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (security fix) |
| Related records | [ADR-005](../decisions/ADR-005-github-actions-orchestration.md) (long-lived cluster-admin credentials on the host); [CHG-2026-12-05-production-debug-slo](CHG-2026-12-05-production-debug-slo.md) (the pod-proxy scrape job) |
| Configuration items | Role `monitoring`: tasks, compose template, new `files/prometheus-scraper.yaml` (namespace `kif-monitoring`, ServiceAccount `prometheus-scraper`, its token Secret, ClusterRole/Roles and bindings); `monitoring/prometheus/prometheus.yml` (jobs `kubernetes-cadvisor`, `kube-state-metrics`, `production-debug-mcp`); CI `promtool check config`; [production-debug incident sessions runbook](../runbooks/production-debug-incident-sessions.md) |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus restarts once (about 10 s). New RBAC objects only; nothing existing in the cluster changes. If a permission is missing, the affected targets go down and playbook 13 fails at "Wait for every scrape target to be up", loudly, with monitoring of the API path (blackbox probes) unaffected |
| Error budget at approval | **Exhausted** (2026-12-07). Allowed under freeze exception 2 (security fix); also off the API path (host monitoring and three new RBAC objects). Undone in one step: see Backout |
| Requested by | Platform owner, 2026-12-07; prepared by Claude |
| Status | **Applied 2026-12-08** (playbook 13, after the fix in #66). S2 to S5 passed; S6 waits for the next production-debug session |

## Justification

Prometheus scraped cAdvisor, kube-state-metrics and the production-debug MCP
pods with the kubeadm admin client certificate, copied from the kubeconfig:

| Gap | Why it matters |
|---|---|
| A metrics reader held **cluster-admin** | Anyone who could read Prometheus's config directory could do anything in the cluster |
| The private key sat on the host as a **world-readable** file (`0644`, for the container's uid) | Only the private parent directory protected it |
| The install task had **no `no_log`** | Ansible prints a loop's items, so every run of playbook 13 printed the certificate and private key into the playbook output |

## Design

- **Identity.** A ServiceAccount, `kif-monitoring/prometheus-scraper`, with
  only what the three jobs use:

  | Job | Permission |
  |---|---|
  | `kubernetes-cadvisor` | `get nodes/proxy` (cluster) |
  | `kube-state-metrics` | `get services/proxy` in `kube-system`, on `kube-state-metrics` only |
  | `production-debug-mcp` | `get, list, watch pods` and `get pods/proxy` in `debug-system` |

  No secrets, no writes, no other namespaces. Its token is a
  `kubernetes.io/service-account-token` Secret: rotated by deleting the
  Secret and re-running playbook 13. `automountServiceAccountToken: false`:
  no pod runs as it.
- **On the host.** Playbook 13 applies the manifest, reads the token
  (`no_log`), writes it to `secrets/prometheus-kubernetes-token` (directory
  `0700`) and bind-mounts that one file read-only into Prometheus. It
  **deletes** `kubernetes-client.crt` and `kubernetes-client.key` from the
  Prometheus config directory. Only the public cluster CA is still copied.
- **No credential in output.** Every task that reads the kubeconfig or the
  token sets `no_log`; a test fails if a new one does not.

**Residual risk.** `nodes/proxy` reaches each kubelet's API, not only its
metrics endpoint: far narrower than cluster-admin, but not read-only metrics.
The kubelets are not reachable from the host directly; scraping them with
`nodes/metrics` would need that route. Recorded as a follow-up, not done
here.

## Implementation (owner)

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

The run must end with `failed=0` (it waits for every scrape target to be
up). No token or certificate text may appear in the output; with `-v`, the
token tasks print `censored`.

**First apply, 2026-12-07: failed, no impact.** Playbook 13 stopped at
"Apply the Prometheus scrape identity": the `kubernetes.core.k8s` modules
need the Python `kubernetes` library, which the host does not have (the
other roles use the `helm` binary or `kubectl`). It failed before the
restart handler, so Prometheus kept running on the previous credential.
Fixed by using `kubectl`, as `roles/vault-kubernetes-prereqs` does; the
three tasks were then run against a stand-in `kubectl` with a sample token
(file written `0644`, the token absent from the output even with `-v`).
Lesson: a change that adds an Ansible module must be run, not only linted
and dry-run with another tool.

## Test plan

| # | Test | Pass when |
|---|---|---|
| S1 | CI: `tests/test_prometheus_scrape_identity.py` (no client certificate in the Prometheus config; every API-server job and its discovery use the token; no task reads `client-key-data`; every task touching the token or kubeconfig sets `no_log`; the old files are removed; the token is mounted into Prometheus only; the RBAC is exactly the table above, with no wildcards or writes; bindings name only the scraper). `promtool check config` with the token mounted. `kubectl apply --dry-run=server` of the manifest against the cluster (run while preparing) | CI green |
| S2 | Playbook 13 | `failed=0`; no token or certificate text in the output |
| S3 | After the run: `ls ~/.local/share/kubernetes-in-finance/monitoring/config/prometheus/` | No `kubernetes-client.*` |
| S4 | Targets: `up{job=~"kubernetes-cadvisor\|kube-state-metrics"}` | 6 series, all `1` |
| S5 | Least privilege, as the scraper (`SA=system:serviceaccount:kif-monitoring:prometheus-scraper`): `kubectl auth can-i --as=$SA get nodes --subresource=proxy`; `... list secrets -A`; `... delete pods -n debug-system`; `... get services/kube-state-metrics:http --subresource=proxy -n kube-system`; `... get services/coredns --subresource=proxy -n kube-system` | `yes`, `no`, `no`, `yes`, `no` |
| S6 | The next production-debug session | The MCP target is discovered and up |

## Backout

Revert this change and re-run playbook 13: it reinstalls the previous
credential files and Prometheus configuration. Then remove the identity:

```bash
kubectl delete clusterrolebinding,clusterrole kif:prometheus-scraper
kubectl delete rolebinding,role kif:prometheus-scraper -n kube-system
kubectl delete rolebinding,role kif:prometheus-scraper -n debug-system
kubectl delete namespace kif-monitoring
```

## Results (2026-12-08)

| # | Result |
|---|---|
| S2 | Playbook 13: `ok=39 changed=7 failed=0` |
| S3 | No `kubernetes-client.*` in the Prometheus config directory; the token file is present and mounted read-only at `/etc/prometheus-secrets/kubernetes-token` |
| S4 | 6 series, all `1`: cAdvisor on all five nodes and kube-state-metrics. No scrape target down |
| S5 | `yes`, `no`, `no`, `yes`, `no`, as expected: node proxy and kube-state-metrics only; no secrets, no writes, no other service proxy |
| S6 | Pending: the next production-debug session |

Follow-up: [CHG-2026-12-08-credentials-never-in-automation](CHG-2026-12-08-credentials-never-in-automation.md)
takes the token and the kubeconfig out of Ansible variables altogether.
