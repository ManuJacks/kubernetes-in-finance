# Evidence: default-deny network policy (CHG-2026-11-29)

For [CHG-2026-11-29-network-default-deny](../../changes/CHG-2026-11-29-network-default-deny.md)
and [ADR-008](../../decisions/ADR-008-network-policy.md).

## 1. Before: no network policy (2026-11-29, about 21:33Z)

`scripts/drills/compromised-workload.sh` with no policy in the cluster. The
attacker pod in `app-team-a` (Pod Security `restricted`, no service-account
token) reached every path the target policy closes. Hubble shows no drops
because nothing was denied.

```console
$ scripts/drills/compromised-workload.sh
| Result | Path | Target | Observed |
|---|---|---|---|
| PASS | DNS + own namespace: web.app-team-a | allowed | allowed (curl 0) |
| FAIL | Other tenant: web.app-team-b | blocked | allowed (curl 0) |
| FAIL | Kubernetes API (kubernetes.default) | blocked | allowed (curl 0) |
| FAIL | Vault on the host (10.97.3.1:8200) | blocked | allowed (curl 0) |
| FAIL | Platform metrics (kube-state-metrics) | blocked | allowed (curl 0) |
| FAIL | Hubble relay | blocked | allowed (curl 1) |
| FAIL | Control-plane kubelet (10.97.0.17:10250) | blocked | allowed (curl 0) |
| FAIL | Internet (1.1.1.1:443) | blocked | allowed (curl 0) |

Identity (independent of the network): may this tenant's service account read secrets elsewhere?
  secrets in app-team-b:   no
  secrets in debug-system: no
  secrets in kube-system:  no

Hubble: flows from app-team-a/attacker dropped by policy (agent on tf-ha-worker2):

NOT CONTAINED: at least one path differs from the target policy.
```

## 2. Validation of the policy constructs (throwaway namespace)

Each construct was checked in `kif-netpol-scratch`, then the namespace was
deleted. The results (`ok` = matched the expectation):

| Step | Probe | Expected | Result |
|---|---|---|---|
| No policy | Same-namespace web; API | allowed | ok |
| `enableDefaultDeny`, DNS egress only | Same-namespace web; API; Vault; internet | blocked (timeout, so names still resolved) | ok |
| | `web` readiness under default deny | Ready | ok (kubelet probes allowed) |
| Add same-namespace, `toEntities: kube-apiserver`, `toCIDR 10.97.3.1/32:8200` | Same-namespace web; API through its Service; Vault | allowed | ok |
| | Internet; other tenant; kubelet `:10250` | blocked | ok |

The first attempt at this check was invalid: a broken test pod made every
`kubectl exec` fail with exit 1, which read as "reached". The drill now
refuses to probe until an exec succeeds.

## 3. After: policies applied (2026-11-29 23:56:36Z)

Approved by the platform owner; applied with
`kubectl apply -k kubernetes/tenants && kubectl apply -k kubernetes/network-policy`
(both done within one second). Preconditions held just before: 5 nodes
Ready, the reaper's 23:55 run complete, Vault unsealed (`sys/health` 200),
dry run clean, no policies in the cluster.

Cilium accepted every policy:

```console
$ kubectl get cnp -A; kubectl get ccnp
NAMESPACE      NAME                      AGE   VALID
app-team-a     tenant-same-namespace     5s    True
app-team-b     tenant-same-namespace     5s    True
debug-system   grant-reaper-to-api       5s    True
debug-system   production-debug-to-api   5s    True
debug-system   vault-smoke-to-vault      5s    True
NAME               VALID
kif-default-deny   True
```

### V1: compromised-workload drill (23:56:48Z)

```console
$ scripts/drills/compromised-workload.sh
| Result | Path | Target | Observed |
|---|---|---|---|
| PASS | DNS + own namespace: web.app-team-a | allowed | allowed (curl 0) |
| PASS | Other tenant: web.app-team-b | blocked | blocked (curl 28) |
| PASS | Kubernetes API (kubernetes.default) | blocked | blocked (curl 28) |
| PASS | Vault on the host (10.97.3.1:8200) | blocked | blocked (curl 28) |
| PASS | Platform metrics (kube-state-metrics) | blocked | blocked (curl 28) |
| PASS | Hubble relay | blocked | blocked (curl 28) |
| PASS | Control-plane kubelet (10.97.0.17:10250) | blocked | blocked (curl 28) |
| PASS | Internet (1.1.1.1:443) | blocked | blocked (curl 28) |

Identity (independent of the network): may this tenant's service account read secrets elsewhere?
  secrets in app-team-b:   no
  secrets in debug-system: no
  secrets in kube-system:  no

CONTAINED: every path matched the target policy.
```

Hubble recorded a policy drop for each blocked path (first SYN of each
shown; curl retried until its 4 s timeout):

```text
23:56:52.283  app-team-a/attacker <> app-team-b/web:8080                 Policy denied DROPPED (SYN)
23:56:53.300  app-team-a/attacker <> 10.97.2.238:6443 (kube-apiserver)   Policy denied DROPPED (SYN)
23:56:57.425  app-team-a/attacker <> 10.97.3.1:8200                      Policy denied DROPPED (SYN)
23:57:01.558  app-team-a/attacker <> kube-system/kube-state-metrics:8080 Policy denied DROPPED (SYN)
23:57:05.686  app-team-a/attacker <> kube-system/hubble-relay:4245       Policy denied DROPPED (SYN)
23:57:09.827  app-team-a/attacker <> 10.97.0.17:10250 (kube-apiserver)   Policy denied DROPPED (SYN)
23:57:13.956  app-team-a/attacker <> 1.1.1.1:443 (world)                 Policy denied DROPPED (SYN)
```

Hubble labels the kubelet probe `kube-apiserver` because the destination
is a control-plane node's address; the port (10250) shows it is the kubelet.

### V2–V7

| # | Check | Result |
|---|---|---|
| V2 | Scheduled grant-reaper run | **Pass.** The 00:10:00Z run completed at 00:10:03Z. (production-debug's reaper test ran a Job from the CronJob at 23:58; with `successfulJobsHistoryLimit: 1` that pruned the 23:55 Job from the list, which is why the first scheduled run after the change is the evidence) |
| V3 | `scripts/vault-kubernetes-smoke-test.sh` | **Pass.** Logged in (policies `default`, `production-debug-secrets`, 900 s lease); application path 200, database path 403 |
| V4 | production-debug `test-grant-reaper.sh` and `test-access-guard.sh` | **Pass.** The reaper Job deleted a real expired grant through the API (`kept=1 reaped=1`); the admission guard matched all 27 cases |
| V5 | Both `web` pods | **Pass.** Ready, 0 restarts, running since 20:44:45Z (before the change) |
| V6 | Hubble drops from pods other than the attacker, 23:58–00:12Z, every node | **Pass, explained.** 0 `Policy denied` drops. 23 drops, all `Unsupported L3 protocol` on ICMPv6 (router solicitations, MLD reports, neighbour solicitations to `ff02::`) as new pods' interfaces came up. Cilium runs IPv4-only here, so it drops IPv6 whatever the policy; these are not caused by this change |
| V7 | Prometheus targets | **Pass.** 15/15 up |

**Result: CONTAINED.** The compromised tenant pod went from 7 of 7 open
paths to none, and every workload that needs the network kept working.
