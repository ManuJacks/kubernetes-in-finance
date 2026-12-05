# CHG-2026-12-05: Flux installs production-debug from its signed Helm chart

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-011](../decisions/ADR-011-gitops-flux.md) (Flux); production-debug [ADR 011](https://github.com/ManuJacks/production-debug/blob/main/docs/adr/011-helm-chart-for-the-standing-install.md) (the Helm chart); [CHG-2026-11-30-flux-gitops](CHG-2026-11-30-flux-gitops.md); [error budget policy](../observability/error-budget-policy.md#2026-12-05-still-frozen-the-freezes-records-reviewed), decision 3 |
| Configuration items | `flux-system`: helm-controller v2.9.1 (Flux 2.9.1), its CiliumNetworkPolicy, source-controller egress (ghcr.io, pkg-containers.githubusercontent.com, tuf-repo-cdn.sigstore.dev, rekor.sigstore.dev); OCIRepository and HelmRelease `production-debug`; Kustomization `kif-production-debug`; Helm release `kube-system/production-debug` (35 objects: production-debug's admission policies, RBAC, grant reaper, worker inspector, debug pod, network policies, lab break-glass and egress) |
| Implemented by | `kubectl apply --server-side --field-manager=kustomize-controller` of `kubernetes/flux` and `kubernetes/production-debug`, with `kif-flux` suspended; then this pull request; then `kif-flux` resumed |
| Risk | **Moderate.** Helm takes over 35 live objects, including four cluster-wide admission policies. A wrong value could change a policy; a failed install could leave the release half-applied. Mitigated: the chart renders the same objects as the kustomize files it is generated from (production-debug's own test, and V4 here); objects are adopted, not recreated; install failures are not retried blind; the session namespaces are kept on uninstall |
| Error budget at approval | **Exhausted**, −97.4 min, 107.3 counted hours (2026-12-05 10:01Z). **Error budget exception** (platform owner override): the chart includes cluster-wide admission policies, so no freeze exception covers it. The platform owner asked for this change on 2026-12-05 knowing it needed an override. Reason: it removes the lab's last hand-applied install, which caused the drift and the stale standing pod found on 2026-12-05, and makes the API path's admission policies drift-corrected like the rest of the platform |
| Pull request | [#38](https://github.com/ManuJacks/kubernetes-in-finance/pull/38) |
| Status | **Implemented 2026-12-05 10:01–10:09 UTC**, at the platform owner's request |

## Why

production-debug was the one part of the platform still installed by hand
(`kubectl apply -k gitops/clusters/lab` in production-debug). On
2026-12-05 that left drift (a namespace label a test script removed) and a
dead standing pod nobody saw (below). With Flux, a release reaches the lab
only as a reviewed commit that changes two digests, the chart is fetched
only if production-debug's release workflow signed it, and a hand edit is
put back.

## Migration

1. `flux suspend kustomization kif-flux`, so `main` could not revert the
   new controller while it was tested.
2. The 35 objects the chart renders (with the values in
   `kubernetes/production-debug/helmrelease.yaml`) were labelled
   `app.kubernetes.io/managed-by=Helm` and annotated with the release name
   and namespace, so Helm adopts them instead of refusing them.
3. `kubernetes/flux` applied: helm-controller and the network policies.
4. `kubernetes/production-debug` applied: the OCIRepository, then the
   HelmRelease.
5. After merge: `flux resume kustomization kif-flux`;
   `kif-production-debug` takes over the two objects from `main`.

## Verification and evidence

| # | Check | Result |
|---|---|---|
| V1 | OCIRepository: chart `sha256:4ef52f87…` fetched, `SourceVerified=True` ("verified signature of revision …") | PASS |
| V2 | Negative: the same chart with the identity set to another workflow is refused: `VerificationError: none of the expected identities matched` | PASS |
| V3 | HelmRelease Ready; release `kube-system/production-debug` revision 2 deployed (revision 1 failed: see "Found") | PASS |
| V4 | `kubectl diff -k gitops/clusters/lab` (production-debug v0.5.0) against the live objects: only Helm's labels and annotations, the image now pinned by digest, and a trailing newline in one ConfigMap script | PASS |
| V5 | production-debug `test-access-guard.sh` 45/45, `test-operator-guard.sh` 44/44, `test-grant-reaper.sh` (kept 1, reaped 2) under Helm ownership | PASS |
| V6 | **Drift drill**: grant reaper schedule edited by hand to `0 0 1 1 *`; `flux reconcile helmrelease production-debug`: events `DriftDetected` then `DriftCorrected`, schedule back to `*/5 * * * *` within 2 s of the reconcile | **CORRECTED** |
| V7 | Memory: helm-controller 64 Mi (`kubectl top`), within its 256 Mi limit | PASS |

## Found during the change

The first install timed out waiting for the standing pod
`debug-system/production-debug`. It had been dead since 2026-12-04
20:18:42Z: SIGKILLed (exit 137) when containerd restarted on its worker
during a production-debug rehearsal, with `restartPolicy: Never`, so it
never came back. Nothing alerted on it. It was deleted and Helm recreated
it. Follow-up for production-debug: the standing pod should survive a
container-runtime restart.

**Resolved by production-debug 0.5.2**
([CHG-2026-12-05-production-debug-0.5.2](CHG-2026-12-05-production-debug-0.5.2.md)).
The pod also expired after 1 hour by design (`activeDeadlineSeconds`), so a
restart policy alone could not keep it. It left the chart, and is applied
on demand with `restartPolicy: OnFailure`.

## Backout

```bash
flux suspend kustomization kif-production-debug
kubectl -n flux-system delete helmrelease production-debug   # uninstalls: policies and RBAC go; debug-system and debug-operator are kept
# then reinstall by hand from production-debug: kubectl apply -k gitops/clusters/lab
```

To keep the objects but stop Flux managing them, suspend the HelmRelease
instead of deleting it.
