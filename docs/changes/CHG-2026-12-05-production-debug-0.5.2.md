# CHG-2026-12-05: production-debug 0.5.2 on the lab (debug pod leaves the release)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [CHG-2026-12-05-flux-production-debug](CHG-2026-12-05-flux-production-debug.md) ("Found during the change"); production-debug [0.5.2](https://github.com/ManuJacks/production-debug/releases/tag/v0.5.2) and its [ADR 011](https://github.com/ManuJacks/production-debug/blob/main/docs/adr/011-helm-chart-for-the-standing-install.md) amendment |
| Configuration items | HelmRelease `flux-system/production-debug`, OCIRepository `flux-system/production-debug`; Helm release `kube-system/production-debug`; pod `debug-system/production-debug` (deleted) |
| Implemented by | This pull request; Flux applies it |
| Risk | Low. The chart's only change is that it no longer renders the general-purpose debug pod, so Helm deletes it. The admission policies, RBAC, network policies, grant reaper and worker inspector render the same apart from the image tag. Incident sessions do not use that pod |
| Error budget at approval | **Exhausted**, −95.4 min, 110.7 counted hours (2026-12-05 13:22Z). Allowed under freeze exceptions 1 and 3: it fixes the dead standing pod the previous change found, deletes one pod in `debug-system`, off the API path, and is undone in one step by reverting the two digests |
| Pull request | [#44](https://github.com/ManuJacks/kubernetes-in-finance/pull/44) (first opened as #43 against `development` by mistake) |
| Status | DRAFT |

## Why

The debug pod expires after 1 hour by design (`activeDeadlineSeconds:
3600`, production-debug ADR-SEC-001), and nothing recreates a bare pod.
While the chart owned it, the HelmRelease stayed Ready over a dead pod
(the pod recreated at 10:08Z expired at 11:08Z), the next install or upgrade
would time out waiting for it, as the first one did, and a hand-made pod
with a different spec stopped the release reconciling (`StateError`, pod
spec cannot be patched; seen on 2026-12-05 13:00Z). From 0.5.2 the pod is
applied on demand from production-debug's `k8s/debug-pod.yaml`, with
`restartPolicy: OnFailure`.

## Verification and evidence

DRAFT

## Backout

Revert this pull request: Flux installs 0.5.1 again and recreates the
standing pod.
