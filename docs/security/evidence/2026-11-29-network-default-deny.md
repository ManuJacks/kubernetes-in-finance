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

## 3. After: policies applied

Pending approval of the change.
