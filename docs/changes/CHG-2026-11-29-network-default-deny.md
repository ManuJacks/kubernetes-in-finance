# CHG-2026-11-29: Default-deny network policy (phase 1)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-008](../decisions/ADR-008-network-policy.md); [platform assurance](../assurance/PLATFORM_ASSURANCE.md) ("Default-deny network policy") |
| Configuration items | CiliumClusterwideNetworkPolicy `kif-default-deny`; CiliumNetworkPolicies `tenant-same-namespace` (`app-team-a`, `app-team-b`) and `grant-reaper-to-api`, `production-debug-to-api`, `vault-smoke-to-vault` (`debug-system`) |
| Implemented by | `kubectl apply -k kubernetes/tenants` and `kubectl apply -k kubernetes/network-policy` |
| Risk | **Moderate.** A wrong allow silently cuts a workload off (drops are silent). The ones that matter: the grant reaper (grant expiry), the Vault smoke test, and the production-debug pods. Mitigated by validating each construct in a throwaway namespace first, a server-side dry run, static tests, a scripted live check right after applying, and a one-command backout. `kube-system`, monitoring and the API are not selected |
| Change window | Operator present; about 20 minutes; nothing else changing in the cluster |
| Pull request | [#21](https://github.com/ManuJacks/kubernetes-in-finance/pull/21) (policies, merged 396ed7c); results in the close-out pull request |
| Status | **Implemented 2026-11-29 23:56:36Z.** Approved by the platform owner; V1–V7 passed |

## Justification

A compromised tenant pod reaches another tenant, the Kubernetes API, Vault,
the platform metrics, Hubble, a control-plane kubelet and the internet: all
7 paths that should be closed (ADR-008, Context;
[evidence](../security/evidence/2026-11-29-network-default-deny.md) section 1).

## Preconditions

1. Server-side dry run of both kustomizations succeeds. Done 2026-11-29:
   6 policies accepted by the live Cilium CRDs.
2. `python3 -m pytest tests/test_network_policy.py tests/test_tenant_namespaces.py` passes.
3. All 5 nodes Ready. The grant reaper's last run completed. Vault unsealed.
4. A "before" run of `scripts/drills/compromised-workload.sh` is recorded.
   Done: [evidence](../security/evidence/2026-11-29-network-default-deny.md) section 1.

## Implementation

1. Apply the two kustomizations back to back. Either one alone leaves its
   selected pods under default deny without the other's allows, so for a
   second those pods have no DNS (or no API). Nothing depends on that
   window: the tenants have no callers and the reaper runs every 5 minutes.
   ```bash
   kubectl apply -k kubernetes/tenants && kubectl apply -k kubernetes/network-policy
   ```
2. Confirm Cilium accepted every policy: `kubectl get cnp -A` and
   `kubectl get ccnp` show `VALID` true.
3. Verify (below), capturing output for the evidence file.

## Verification and evidence

| # | Check | Pass when |
|---|---|---|
| V1 | `scripts/drills/compromised-workload.sh` | **CONTAINED**: own namespace and DNS reachable; the 7 other paths blocked, with Hubble drop records |
| V2 | Next grant-reaper run (at most 5 min) | Job `Complete` |
| V3 | `scripts/vault-kubernetes-smoke-test.sh` | 200 / 403 as before |
| V4 | production-debug `scripts/test-grant-reaper.sh` and `scripts/test-access-guard.sh` | Pass (the reaper test needs the in-cluster reaper to delete a real grant) |
| V5 | Both `web` pods | Ready; no restarts |
| V6 | Hubble: drops from any pod other than the attacker, over 15 min | None, or each one explained |
| V7 | Prometheus targets | 15/15 up (expected unaffected: `kube-system` and the host are not selected) |

Evidence goes to `docs/security/evidence/2026-11-29-network-default-deny.md`.
The [platform assurance](../assurance/PLATFORM_ASSURANCE.md) row moves to
**Proven** in the same pull request.

## Backout plan

```bash
kubectl delete -k kubernetes/network-policy
kubectl -n app-team-a delete cnp tenant-same-namespace
kubectl -n app-team-b delete cnp tenant-same-namespace
```

With no policy selecting a pod, Cilium allows everything again, which is the
state before this change. Trigger: V2, V3 or V4 fails and cannot be fixed by
correcting one allow within 15 minutes.

## Trade-offs accepted

- `kube-system` stays open in this phase (ADR-008, Consequences).
- Host traffic is not filtered (the Cilium host firewall stays off).
- New namespaces start closed: whoever creates workloads writes their allows.

## Post-implementation review

| Question | Answer |
|---|---|
| Implemented as planned? | Yes: the two applies, back to back, as written |
| Success check met? | Yes. The drill reports CONTAINED with a Hubble drop for each of the 7 paths; V2–V7 pass ([evidence](../security/evidence/2026-11-29-network-default-deny.md) section 3) |
| Unplanned impact? | None. Two things looked odd and were explained: the reaper's Job list was briefly empty (the history limit of 1, after the reaper test's own Job), and Hubble shows IPv6 drops that Cilium makes regardless of policy |
| Lesson | Validating each construct in a throwaway namespace first meant the live apply had no surprises. A V6-style watch needs to separate `Policy denied` from other drop reasons, or noise looks like breakage |
