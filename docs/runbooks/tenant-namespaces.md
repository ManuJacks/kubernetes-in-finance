# Tenant namespaces

Application namespaces are owned by the platform and produced by the golden
path ([ADR-010](../decisions/ADR-010-golden-path-onboarding.md)): one
reviewed request per tenant in `kubernetes/tenants/requests/`, from which
`scripts/onboard-tenant.py` generates everything else. Each tenant gets:

- Pod Security `restricted` enforced (plus `warn` and `audit`).
- A `ResourceQuota` from a size preset, and default container limits.
- A `kif.io/tenant` label naming the owning team.
- Service account `app` (no token mounted by default).
- The built-in `edit` role for group `kif:tenant:<tenant>`, in that
  namespace only. The admission guard `kif-tenant-guard` stops the team
  writing NetworkPolicy, so it cannot reopen the default deny.
- Network policy: its own namespace only (ADR-008), plus Vault for pods
  labelled `kif.io/vault-client: "true"` if the request asks for Vault.
- Optionally, a small non-root sample workload (`web`).

| Namespace | Tenant | Diagnosable | Vault |
|---|---|---|---|
| `app-team-a` | team-a | yes | no |
| `app-team-b` | team-b | yes | no |
| `app-team-c` | team-c | no | yes |

## Onboard a tenant

1. Add `kubernetes/tenants/requests/<tenant>.yaml` (copy an existing one;
   every field is required, and the script rejects anything else).
2. Generate, test and open a pull request with the request and its output:
   ```bash
   python3 scripts/onboard-tenant.py
   python3 -m pytest tests
   ```
   CI runs `scripts/onboard-tenant.py --check`, so the generated files must
   match the requests. Never edit `app-*.yaml` by hand.
3. Merge. Flux applies `main` within 5 minutes, the admission guard and
   network baseline before tenants (`kubernetes/flux/sync.yaml`). Don't
   `kubectl apply` by hand: Flux puts the cluster back to `main`. To see it
   land:
   ```bash
   export KUBECONFIG=~/.kube/kubernetes-in-finance.conf
   flux get kustomizations    # kif-tenants at the merge commit
   ```
4. If the request has `vault: true`, a Vault administrator runs, with their
   own login (`vault login -method=userpass username=<admin>`):
   `scripts/vault-onboard-tenant.sh app-<tenant>`. It writes a policy and a
   role, not secrets.
5. If it has `diagnosable: true`, add the namespace to production-debug's
   `access/<env>.namespaces` (see Diagnostic access).
6. Prove it:
   ```bash
   scripts/drills/tenant-onboarding.sh app-<tenant> app-team-a
   ```
   Every line must PASS, ending in **ONBOARDED**.

To remove a tenant, delete its request, regenerate (which removes the
generated files), and merge. Flux then prunes the tenant's objects but
**not its namespace** (annotation `kustomize.toolkit.fluxcd.io/prune:
disabled`); delete the namespace by hand after review, as a separate step.

## Alerts

`TenantQuotaNearlyFull` (ticket): a tenant has used 90% of a quota
resource for 15 minutes. Its next rollout or scale-up may be rejected.
Check `kubectl -n <ns> describe resourcequota tenant-quota`. Then either
the team frees capacity, or the platform changes the request's `size` in
a reviewed change.

## Diagnostic access

Nothing here grants access to anyone. Two independent approvals are needed
before [production-debug](https://github.com/ManuJacks/production-debug) can
read a tenant namespace, and only for the length of an incident:

| Approval | Owner | Where | Enforced by |
|---|---|---|---|
| Namespace label `production-debug/diagnosable: "true"` | Platform (this repo) | `diagnosable: true` in `kubernetes/tenants/requests/<tenant>.yaml` | API server: ValidatingAdmissionPolicy `production-debug-access-guard` |
| Namespace listed in `access/<env>.namespaces` | production-debug maintainers | production-debug repo | `scripts/grant-incident-access.sh` |

A new tenant namespace is **not** diagnosable by default. To approve one, set
`diagnosable: true` in its request, regenerate, merge, and list the namespace
in production-debug's allowlist. To withdraw approval, set `diagnosable:
false` and merge; Flux removes the label within 5 minutes. **Do not remove
the label with `kubectl label`:** Flux owns it and puts it back on its next
run, so approval would look withdrawn and quietly return.

For an urgent withdrawal before a merge can land, suspend Flux for tenants,
remove the label, and record the suspension in the change record. Resume
Flux once the merge is in:

```bash
flux suspend kustomization kif-tenants
kubectl label namespace <ns> production-debug/diagnosable-
# ... merge the request change, then:
flux resume kustomization kif-tenants
```

Existing bindings are not removed automatically (admission only checks new
requests), so revoke any open grant too:

```bash
<production-debug>/scripts/grant-incident-access.sh revoke <ns>
```
