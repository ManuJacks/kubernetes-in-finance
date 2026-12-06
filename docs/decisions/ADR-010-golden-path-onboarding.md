# ADR-010: Golden-path tenant onboarding

- **Status:** Accepted 2026-11-30. Applied by
  [CHG-2026-11-30-golden-path-onboarding](../changes/CHG-2026-11-30-golden-path-onboarding.md);
  all three tenants ONBOARDED
- **Scope:** application tenants (`app-*` namespaces)
- **Date:** 2026-11-30
- ADR-009 is [Vault availability](ADR-009-vault-availability.md): one node, single point of failure accepted (2026-12-06).

## Context

Tenants `app-team-a` and `app-team-b` were written by hand, one YAML file
each. Every platform guarantee had to be remembered and copied:

- Pod Security `restricted`
- a quota sized for the 950 MiB workers
- the production-debug approval label
- since ADR-008, a network policy, without which a new tenant's pods get DNS
  and nothing else

Nothing gave the owning team access, and nothing connected a tenant to Vault.
A third tenant would have meant copying a file and hoping nothing was missed,
and a reviewer had no way to tell a deliberate difference from a slip.

## Decision

### One request per tenant

A tenant is a reviewed request, `kubernetes/tenants/requests/<tenant>.yaml`.
Every field must be present, and the platform offers nothing else:

| Field | Values | What it controls |
|---|---|---|
| `tenant` | 3–22 characters: lowercase letters, digits, `-` | The namespace is always `app-<tenant>`, so a request cannot claim `kube-system` or `debug-system` |
| `owner_group` | Exactly `kif:tenant:<tenant>` | The group that gets `edit`, so a request cannot name `system:masters` or another team |
| `size` | `small` (more presets later) | The quota; teams pick a size, not numbers |
| `diagnosable` | `true` / `false` | The production-debug approval label. production-debug's allowlist must also agree (two owners) |
| `vault` | `true` / `false` | A Vault policy and role, and egress to Vault for labelled pods |
| `sample_workload` | `true` / `false` | The small `web` app that the drills and production-debug use |

### Generated, not hand-written

`scripts/onboard-tenant.py` turns each request into `app-<tenant>.yaml`,
and lists every tenant in the kustomization. For `vault: true` it also
writes `vault/policies/tenant-app-<tenant>.hcl`. Each tenant gets:

| Object | Purpose |
|---|---|
| Namespace | Pod Security `restricted` (enforce, warn, audit); `kif.io/tenant`; since 2026-11-30 the image-verification opt-in (ADR-012) and never pruned by Flux (ADR-011) |
| ResourceQuota `tenant-quota` | The size preset |
| LimitRange `tenant-defaults` | Containers that set no resources still get requests and limits, so the quota does not reject them outright |
| ServiceAccount `app` | The workload identity; no token is mounted unless a pod asks for one |
| RoleBinding `tenant-edit` | The team's group gets the built-in `edit` role, in this namespace only |
| CiliumNetworkPolicy `tenant-same-namespace` | ADR-008: pods reach their own namespace only |
| CiliumNetworkPolicy `tenant-to-vault` (Vault tenants) | Pods labelled `kif.io/vault-client: "true"` may reach Vault: one host address, port 8200 |
| `web` Deployment and Service (optional) | Runs as service account `app`; signed Chainguard nginx by digest since ADR-012 |

`--check` regenerates in memory and fails on any difference: CI runs it,
so a hand edit or a request changed without regenerating fails the build.
Removing a request removes its generated files.

### What the team may do

`edit` lets the team run workloads in its namespace. It does not let the
team change RBAC, the quota, the LimitRange, the namespace or its labels,
or Cilium policies (`edit` has no `cilium.io` rules). One gap had to be
closed: `edit` includes Kubernetes `NetworkPolicy`, and Cilium adds every
allow together. Without a guard, a team could write
`ipBlock: 0.0.0.0/0` and reopen what the default deny closes. The
ValidatingAdmissionPolicy `kif-tenant-guard`
(`kubernetes/admission/tenant-guard.yaml`) rejects NetworkPolicy writes
from `kif:tenant:*` groups in tenant namespaces. Extra network access is
requested through the platform, not written by the team.

### Vault

Vault is configured by a person with their own token, as before (ADR-007).
`scripts/vault-onboard-tenant.sh app-<tenant>` writes:

- policy `tenant-app-<tenant>`, which can read only
  `secret/tenants/app-<tenant>/*`
- role `tenant-app-<tenant>`, bound to service account `app-<tenant>/app`
  only, with 15-minute tokens

It writes no secrets: onboarding gives access, not data, so the
administrator needs no write access to tenant secrets.

Vault traffic needs two things: the network allow (by pod label) and the
role (by service account). A pod that has only the label cannot log in,
and a pod that has only the service account cannot reach Vault.

### Monitoring

Workload alerts already cover every namespace. Onboarding adds one rule,
`TenantQuotaNearlyFull` (90% of any quota resource for 15 minutes,
`app-*` only), and the `resourcequotas` collector in kube-state-metrics.

### Proof

`scripts/drills/tenant-onboarding.sh app-<tenant>` checks a live tenant:

- a privileged pod is rejected
- the quota and default limits exist
- the team's access, by impersonation: allowed in its own namespace,
  denied elsewhere and for RBAC, quotas, policy and the namespace
- an allow-all NetworkPolicy from the team is rejected
- the compromised-workload drill reports CONTAINED in this tenant
- for Vault tenants: `app` logs in and may read its own path, but not
  another tenant's. KV answers 404 for a path the token may read that has
  no secret yet, and 403 where the policy denies, so 404 / 403 is the proof

## Alternatives considered

- **Helm chart or Kustomize components.** Both template YAML, but neither
  validates the request: a values file can still set any quota or group.
  A short script with an explicit schema is easier to review here.
- **A custom tenant Role instead of `edit`.** It would be tighter, but
  copying `edit`'s rules goes stale as Kubernetes adds resources. `edit`
  plus one admission guard is smaller to maintain.
- **Tenants write their own network policy.** Rejected: under ADR-008 the
  network boundary belongs to the platform.
- **Wait for Flux.** Flux applies what is in Git; it does not decide what a
  tenant gets. Onboarding comes first, and Flux then applies its output.

## Consequences

- A new tenant is a pull request with a request file, plus its generated
  output. Review the request; CI checks that the output matches it. Since
  ADR-011, merging is what applies it: Flux applies `main`.
- Existing tenants gain a LimitRange, a service account, the team
  RoleBinding and a slightly different header. Their `web` pods restart
  once (the pod template now names service account `app`).
- Team groups exist in RBAC before anyone holds a credential for them. A
  team gets access when the platform issues it a client certificate with
  `O=kif:tenant:<tenant>` (not part of this ADR).
- Only the `small` size exists until a tenant needs another one.
- **Not covered:** extra network allows between tenants or to external
  services, per-tenant dashboards, and per-tenant Vault secret writers.
  Each would be a new request field, decided when it is needed.
