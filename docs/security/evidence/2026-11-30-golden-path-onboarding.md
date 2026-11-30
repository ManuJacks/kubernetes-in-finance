# Evidence: golden-path tenant onboarding (CHG-2026-11-30)

For [CHG-2026-11-30-golden-path-onboarding](../../changes/CHG-2026-11-30-golden-path-onboarding.md)
and [ADR-010](../../decisions/ADR-010-golden-path-onboarding.md).

## 1. Preconditions (2026-11-30 about 00:17Z)

- `scripts/onboard-tenant.py --check`: up to date (5 generated). `pytest`: 145 passed.
- Server-side dry run of `kubernetes/admission`: accepted.
- 5 nodes Ready; Vault `sys/health` 200; default deny in place (6 policies VALID).
- `scripts/drills/compromised-workload.sh`: CONTAINED.

## 2. Implementation

| Time (UTC) | Step | Result |
|---|---|---|
| 00:19:31 | `kubectl apply -k kubernetes/admission` | `kif-tenant-guard` policy and binding created |
| 00:19:31 | `kubectl apply -k kubernetes/tenants` | `app-team-c` created; LimitRange, ServiceAccount `app` and RoleBinding `tenant-edit` added to all three; the `web` pods in `a` and `b` rolled once onto service account `app` |
| about 00:21 | Playbook `06c-kube-state-metrics.yml` | `resourcequotas` collector added; `app-team-c` has 8 `kube_resourcequota` series |
| about 00:22 | Playbook `13-monitoring.yml` | `TenantQuotaNearlyFull` loaded, inactive; 15/15 targets up |
| about 00:26 | `scripts/vault-onboard-tenant.sh app-team-c` (administrator, own login) | Policy and role written. The marker-secret write was refused (403), see section 4 |

## 3. Verification

### V1: `app-team-c`, onboarded by the golden path

```console
$ scripts/drills/tenant-onboarding.sh app-team-c app-team-a
Tenant team-c, namespace app-team-c, team group kif:tenant:team-c

| Result | Check | Expected | Observed |
|---|---|---|---|
| PASS | Privileged pod | rejected | rejected |
| PASS | ResourceQuota tenant-quota | present | present |
| PASS | LimitRange tenant-defaults | present | present |
| PASS | Team: create deployments in app-team-c | yes | yes |
| PASS | Team: read secrets in app-team-c | yes | yes |
| PASS | Team: create deployments in app-team-a | no | no |
| PASS | Team: read secrets in app-team-a | no | no |
| PASS | Team: create rolebindings in app-team-c | no | no |
| PASS | Team: change the quota in app-team-c | no | no |
| PASS | Team: change network policy in app-team-c | no | no |
| PASS | Team: relabel namespace app-team-c | no | no |
| PASS | Team: read secrets in debug-system | no | no |
| PASS | Team: allow-all NetworkPolicy in app-team-c | rejected | rejected |

Network containment (compromised-workload drill in app-team-c):
  | Result | Path | Target | Observed |
  |---|---|---|---|
  | PASS | DNS + own namespace: web.app-team-c | allowed | allowed (curl 0) |
  | PASS | Other tenant: web.app-team-a | blocked | blocked (curl 28) |
  | PASS | Kubernetes API (kubernetes.default) | blocked | blocked (curl 28) |
  | PASS | Vault on the host (10.97.3.1:8200) | blocked | blocked (curl 28) |
  | PASS | Platform metrics (kube-state-metrics) | blocked | blocked (curl 28) |
  | PASS | Hubble relay | blocked | blocked (curl 28) |
  | PASS | Control-plane kubelet (10.97.0.17:10250) | blocked | blocked (curl 28) |
  | PASS | Internet (1.1.1.1:443) | blocked | blocked (curl 28) |
  
| Result | Check | Expected | Observed |
|---|---|---|---|
| PASS | Compromised-workload drill | CONTAINED | CONTAINED |
| PASS | Vault as app-team-c/app | login; own 404, other 403 | login; own 404, other 403 |

ONBOARDED: app-team-c has every platform guarantee.
```

The Vault detail (smoke-test pod as `app-team-c/app`, labelled
`kif.io/vault-client`):

```text
authenticated: true, lease_duration: 900, policies: [default, tenant-app-team-c]
application_path_http_status=404   (secret/tenants/app-team-c/...: allowed, no secret yet)
database_path_http_status=403      (secret/tenants/app-team-a/...: denied)
```

Before the Vault step, the same pod got HTTP 400 ("invalid role") from
Vault. So the network allow (`tenant-to-vault`) worked, and the role was the
only missing piece. In the same namespace, the drill's attacker pod has no
`kif.io/vault-client` label and stays blocked from Vault: reaching Vault
needs the label *and* the service account.

What was rejected, and by what:

```text
# RBAC alone would allow it:
$ kubectl auth can-i create networkpolicies.networking.k8s.io -n app-team-c --as u --as-group kif:tenant:team-c
yes
# The guard refuses it:
Error from server (Forbidden): error when creating "STDIN": networkpolicies.networking.k8s.io "drill-allow-all-egress" is forbidden: ValidatingAdmissionPolicy 'kif-tenant-guard' with binding 'kif-tenant-guard' denied request: Network policy in tenant namespaces is owned by the platform (ADR-008, ADR-010). Ask for an allow in your tenant request.
# The platform admin is not affected (dry run): networkpolicy.networking.k8s.io/admin-probe created (server dry run)

# Pod Security restricted:
Error from server (Forbidden): pods "psa-probe" is forbidden: violates PodSecurity "restricted:latest": privileged (container "psa-probe" must not set securityContext.privileged=true), allowPrivilegeEscalation != false (container "psa-probe" must set securityContext.allowPrivilegeEscalation=false), unrestricted capabilities (container "psa-probe" must set securityContext.capabilities.drop=["ALL"]), runAsNonRoot != true (pod or container "psa-probe" must set securityContext.runAsNonRoot=true), seccompProfile (pod or container "psa-probe" must set securityContext.seccompProfile.type to "RuntimeDefault" or "Localhost")
```

### V2–V6

| # | Check | Result |
|---|---|---|
| V2 | `tenant-onboarding.sh app-team-a app-team-b` and `app-team-b app-team-a` | **Pass.** `ONBOARDED: app-team-a has every platform guarantee.` / `ONBOARDED: app-team-b has every platform guarantee.` (Vault skipped: not requested) |
| V3 | `compromised-workload.sh` (`app-team-a`) | **Pass.** CONTAINED, as part of V2 |
| V4 | All three `web` pods | **Pass.** Ready, 0 restarts after the one planned rollout |
| V5 | Prometheus | **Pass.** 15/15 up; `TenantQuotaNearlyFull` loaded, inactive |
| V6 | production-debug `test-access-guard.sh` | **Pass.** All 27 cases matched |

Also checked: the `debug-system` Vault smoke test still passes (200 / 403)
with the script's new optional variables; the grant reaper's 00:25 run
completed.

## 4. Deviation: no marker secret

`vault-onboard-tenant.sh` originally wrote a non-sensitive marker secret
for the smoke test. The administrator's policy (`kif-admin`) may write
policies and auth roles, but not `secret/tenants/*`, so Vault refused it
(403). Rather than widen `kif-admin`, the marker was dropped. Onboarding
grants access, not data. The smoke test now accepts an expected status, and
for tenants it expects 404 on the tenant's own path: KV answers 404 only
when the policy allows the read, and 403 when it denies.

**Result: ONBOARDED.** Every tenant comes from a reviewed request, and the
live check passes for all three.
