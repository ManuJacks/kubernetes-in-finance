# ADR-011: Flux applies the platform's Kubernetes objects from `main`

- **Status:** Accepted 2026-11-30. Applied by
  [CHG-2026-11-30-flux-gitops](../changes/CHG-2026-11-30-flux-gitops.md)
- **Scope:** `kubernetes/admission`, `kubernetes/network-policy`,
  `kubernetes/tenants`, and `kubernetes/flux` itself

## Context

Reviewed changes were applied by hand with `kubectl apply -k`. Nothing put
the cluster back after a hand edit, and nothing showed that the cluster
matched `main`. With default deny (ADR-008) and generated tenants (ADR-010),
a hand edit to a policy or a quota is a security change that nobody
reviewed.

## Decision

- **Flux 2.9, source-controller and kustomize-controller only.** About
  95 MiB in use for both; the workers have about 1.3 GiB allocatable each.
  No notification- or image-controllers. helm-controller was added on
  2026-12-05 for one purpose, production-debug's signed chart
  ([CHG-2026-12-05-flux-production-debug](../changes/CHG-2026-12-05-flux-production-debug.md)).
- **Source:** `main` of this public repository over HTTPS, so no deploy key
  or token exists in the cluster. Branch protection
  ([CHG-2026-11-30-branch-protection](../changes/CHG-2026-11-30-branch-protection.md))
  makes `main` the reviewed, passing state.
- **Every 5 minutes**, with `prune: true`, the admission guard and network
  baseline before tenants (`dependsOn`). A hand edit is put back on the
  next run, including fields set with `kubectl edit`, `patch` or `label`.
- **Tenant namespaces are never pruned** (`kustomize.toolkit.fluxcd.io/prune:
  disabled`): removing a request cannot delete a namespace with its data.
- **Flux applies its own directory** (`kif-flux`, no prune). The first
  install is by hand: `kubectl apply -k kubernetes/flux`, twice on a
  fresh cluster (the second pass creates the sync objects once their CRDs
  exist).
- **Network:** Flux's own NetworkPolicies are deleted. One of them allows
  all egress, which Cilium would add to the default deny. Instead,
  source-controller may reach `github.com:443` (by name) and the API, and
  kustomize-controller may reach only source-controller and the API.

## Alternatives considered

- **`flux bootstrap`.** It writes a deploy key into the cluster and commits
  to the repository. A public repository needs neither, and commits from
  the cluster would bypass branch protection.
- **Argo CD.** Its UI, repo-server and Redis cost several hundred MiB.
- **Keep applying by hand, plus a drift report.** Drift would still be
  found, but it would stay on the cluster until someone acted.

## Consequences

- A change reaches the cluster by merging; `kubectl apply` by hand is
  undone within 5 minutes. An emergency change is a pull request too.
  The alternative is `flux suspend kustomization <name>`, recorded in the
  change record.
- Removing a policy from `main` removes it from the cluster. Review of
  `kubernetes/` is now review of the cluster.
- **Not covered:** Ansible, Terraform, monitoring and Vault are still
  applied by the operator. No alert yet if a Kustomization stays failed.
- **Amended 2026-12-05:** production-debug is no longer applied by hand.
  Flux installs its Helm chart by digest, only if production-debug's release
  workflow signed it, and corrects drift in its objects.
