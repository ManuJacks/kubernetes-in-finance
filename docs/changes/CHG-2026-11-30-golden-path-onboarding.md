# CHG-2026-11-30: Golden-path tenant onboarding

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-010](../decisions/ADR-010-golden-path-onboarding.md); [ADR-008](../decisions/ADR-008-network-policy.md); [tenant runbook](../runbooks/tenant-namespaces.md); [platform assurance](../assurance/PLATFORM_ASSURANCE.md) |
| Configuration items | ValidatingAdmissionPolicy and binding `kif-tenant-guard`; tenants `app-team-a`, `app-team-b` (regenerated) and `app-team-c` (new); kube-state-metrics collectors (`resourcequotas`); Prometheus rule `TenantQuotaNearlyFull`; Vault policy and role `tenant-app-team-c` |
| Implemented by | `kubectl apply -k kubernetes/admission`; `kubectl apply -k kubernetes/tenants`; Ansible (kube-state-metrics and the monitoring rules); `scripts/vault-onboard-tenant.sh` (run by the Vault administrator) |
| Risk | **Low to moderate.** The `web` pods in `app-team-a` and `app-team-b` restart once (new service account). A wrong admission expression could reject more than intended. It is scoped to NetworkPolicy writes by `kif:tenant:*` groups and dry-run tested first. The new tenant uses about 16 MiB on one worker |
| Change window | Operator present; about 30 minutes; the Vault step needs the administrator's own Vault login |
| Pull request | [#23](https://github.com/ManuJacks/kubernetes-in-finance/pull/23) |
| Status | **Implemented 2026-11-30 00:19:31Z.** Approved by the platform owner; V1–V6 passed |

## Justification

The default deny (ADR-008) makes a hand-written tenant fail closed: a
forgotten policy means a broken tenant, and a forgotten label means a
weaker one. Onboarding must be one reviewed request that produces every
guarantee, and it needs a live check that proves the result.

## Preconditions

1. `python3 scripts/onboard-tenant.py --check` and `python3 -m pytest tests`
   pass; promtool rule tests pass (CI).
2. Server-side dry runs of `kubernetes/admission` and `kubernetes/tenants`
   succeed.
3. The default deny is in place (CHG-2026-11-29), and the drill reports
   CONTAINED for `app-team-a`.
4. Vault unsealed; the administrator can `vault login`.

## Implementation

1. Admission guard first, so no team ever holds `edit` without it:
   `kubectl apply -k kubernetes/admission`.
2. Tenants: `kubectl apply -k kubernetes/tenants`, then
   `kubectl -n app-team-a rollout status deploy/web` (and for `app-team-b`
   and `app-team-c`).
3. Monitoring (adds the `resourcequotas` collector and the new rule):
   ```bash
   cd ansible
   ANSIBLE_CONFIG=ansible.cfg ansible-playbook -i inventory/hosts.yml playbooks/06c-kube-state-metrics.yml
   ANSIBLE_CONFIG=ansible.cfg ansible-playbook -i inventory/hosts.yml playbooks/13-monitoring.yml
   ```
   Confirm that `kube_resourcequota{namespace="app-team-c"}` has series.
4. Vault (administrator, own login, e.g. `vault login -method=userpass username=<admin>`):
   `scripts/vault-onboard-tenant.sh app-team-c`.

## Verification and evidence

| # | Check | Pass when |
|---|---|---|
| V1 | `scripts/drills/tenant-onboarding.sh app-team-c app-team-a` | **ONBOARDED**: every check PASS, including the Vault login (own path 404 = allowed and empty, other tenant 403) |
| V2 | `scripts/drills/tenant-onboarding.sh app-team-a app-team-b` and `app-team-b app-team-a` | ONBOARDED (Vault check skipped: no Vault requested) |
| V3 | `scripts/drills/compromised-workload.sh` | Still CONTAINED |
| V4 | All three `web` pods | Ready after the one restart |
| V5 | Prometheus | 15/15 targets up; `TenantQuotaNearlyFull` loaded and not firing |
| V6 | production-debug `test-access-guard.sh` | 27/27 (the tenant labels it depends on are unchanged) |

Evidence goes to `docs/security/evidence/2026-11-30-golden-path-onboarding.md`.
The assurance rows for onboarding and tenant namespaces are updated in the
same pull request.

## Backout plan

```bash
kubectl delete namespace app-team-c
kubectl delete -k kubernetes/admission
git checkout <previous main> -- kubernetes/tenants && kubectl apply -k kubernetes/tenants
kubectl -n app-team-a delete limitrange tenant-defaults rolebinding tenant-edit sa app
kubectl -n app-team-b delete limitrange tenant-defaults rolebinding tenant-edit sa app
vault delete auth/kubernetes/role/tenant-app-team-c && vault policy delete tenant-app-team-c
```

The admission guard is removed only together with the tenant RoleBindings,
never on its own while any team holds `edit`. Trigger: V2, V3 or V6 fails
and cannot be fixed within 15 minutes.

## Trade-offs accepted

- Team groups get `edit` before any team has a credential for them.
- `edit` is broad within a namespace (for example, reading its Secrets).
  This is the team's own namespace.
- One `small` quota preset only.

## Post-implementation review

| Question | Answer |
|---|---|
| Implemented as planned? | Yes, except that the Vault step writes no marker secret (see Unplanned impact). Applied from the reviewed branch of #23, before merge |
| Success check met? | Yes. All three tenants are **ONBOARDED**; `app-team-c` logs in to Vault and can read only its own path ([evidence](../security/evidence/2026-11-30-golden-path-onboarding.md)) |
| Unplanned impact? | The marker-secret write was refused: `kif-admin` cannot write `secret/tenants/*`. Fixed by dropping the marker rather than widening the admin policy; the smoke test expects 404 (allowed, empty) instead of 200. Vault warned that the role has no `audience`; neither does the existing `prod-debug` role (follow-up) |
| Lesson | A check should prove access with the smallest privilege available: KV's 404-versus-403 shows the policy without anyone writing data. Building the live check first also found the `edit` + NetworkPolicy hole before any team had `edit` |
