# CHG-2026-11-30: Flux applies the platform's Kubernetes objects

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-011](../decisions/ADR-011-gitops-flux.md); [ADR-008](../decisions/ADR-008-network-policy.md); [ADR-010](../decisions/ADR-010-golden-path-onboarding.md); [error budget policy](../observability/error-budget-policy.md#decisions-made-under-this-policy), decision 2 |
| Configuration items | Namespace `flux-system`; source-controller and kustomize-controller v1.9.2 (Flux 2.9.1); GitRepository `kif`; Kustomizations `kif-admission`, `kif-network-policy`, `kif-tenants`, `kif-flux`; tenant namespaces (prune annotation) |
| Implemented by | `kubectl apply --server-side`: components first, then the sync objects |
| Risk | **Moderate.** Flux takes over objects that are already live, with prune enabled. A wrong path or an empty directory on `main` would prune live policy. Mitigated: the first apply is of `main`, which is what is already running (`dc28252`); tenant namespaces are never pruned; the guard and the baseline are applied before tenants |
| Error budget at approval | **Exhausted**, −21.5 min, 77.7 counted hours. Allowed under freeze exception 3: the controllers run on the workers and manage nothing on the API path. Backout is one command |
| Pull request | [#26](https://github.com/ManuJacks/kubernetes-in-finance/pull/26) |
| Status | **Implemented 2026-11-30 04:46:13Z**, at the platform owner's request. `kif-flux` was not Ready until this pull request merged (`kubernetes/flux` was not on `main`); Ready at `cdaab74` since 05:27:45Z |

## Verification and evidence

| # | Check | Result |
|---|---|---|
| V1 | `flux get all`: `kif` source and the admission, network-policy and tenant Kustomizations Ready at `main@sha1:dc282523` | PASS (04:47Z) |
| V2 | First apply changed nothing that runs: `web` pods in all three tenants kept their age (4h28m), no restarts | PASS |
| V3 | source-controller reaches github.com through the `toFQDNs` policy; nothing else is allowed (`tests/test_flux.py`) | PASS |
| V4 | **Drift drill** `scripts/drills/gitops-drift.sh`, no forced reconcile (output below) | **CORRECTED** |
| V5 | `scripts/drills/tenant-onboarding.sh app-team-c app-team-a` after the drill | ONBOARDED, CONTAINED, Vault own 404 / other 403 |
| V6 | Memory: kustomize-controller 43 Mi, source-controller 51 Mi (`kubectl top`) | Within the 256 Mi limits |

Drill output, 2026-11-30, verbatim:

```text
Flux source: main@sha1:dc282523370f6497da0956d18869448283df44ef
Drift made at 2026-11-30T04:48:23Z:
  1. app-team-a quota pods: 6 -> 99
  2. app-team-b rolebinding tenant-edit: deleted
  3. binding kif-tenant-guard: deleted
  (label drill.kif.io/untracked added: Git does not mention it)

| Result | Drift | Observed |
|---|---|---|
| PASS | Quota field changed (pods 99) | restored after 239s |
| PASS | RoleBinding deleted | restored after 239s |
| PASS | Admission guard binding deleted | restored after 219s |
| INFO | Label Git does not mention | removed (server-side apply leaves fields it does not own) |
```

Flux events at the same time: `ValidatingAdmissionPolicyBinding/kif-tenant-guard
created` (kif-admission), `ResourceQuota/app-team-a/tenant-quota configured`
(kif-tenants).

The INFO line's wording was wrong. The script expected the extra label to
survive, and printed "removed" with an explanation that contradicts it.
Flux takes over every field a `kubectl` client set, so even an extra label
is reverted. The script now says so. The result itself is the stronger one:
a hand edit is reverted completely.

## Backout

```bash
kubectl delete -k kubernetes/flux   # controllers, CRDs and sync objects
```

Deleting the Kustomization CRs first with `prune` on would delete what
they manage. Delete the controllers in the same command, which leaves the
managed objects in place, or suspend first: `flux suspend kustomization --all`.

## Post-implementation review

| Question | Answer |
|---|---|
| Implemented as planned? | Yes, with Flux 2.9.1 (the installed CLI) instead of 2.10.1. Upgrading the CLI needs root; the upgrade is a later pull request to `gotk-components.yaml` |
| Unplanned impact? | None found. Flux's shipped `allow-egress` NetworkPolicy would have opened all egress for `flux-system`, but it was deleted in the kustomization before the first apply |
| Lesson | Read what a "standard" install ships with before applying it under a default deny. Under Cilium, one permissive policy anywhere in a namespace is enough to open it |
