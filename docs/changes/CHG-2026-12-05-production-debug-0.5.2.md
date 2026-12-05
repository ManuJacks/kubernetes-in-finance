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
| Status | **Implemented 2026-12-05 13:40 UTC** (Helm upgrade 7 s after #44 merged), at the platform owner's request ("fix the standing pod restart policy") |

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

| # | Check | Result |
|---|---|---|
| V1 | Chart `sha256:01ca7997…` and image `sha256:5550a00a…`: cosign signature from the v0.5.2 release workflow, the image's CycloneDX attestation, and SLSA provenance for both (cosign against GitHub's attestation bundles); a provenance bundle checked against the other artifact is refused | PASS |
| V2 | OCIRepository `production-debug` stored `sha256:01ca7997`, signature verified; HelmRelease Ready, release `kube-system/production-debug` revision 4, chart 0.5.2 | PASS |
| V3 | `debug-system/production-debug` deleted by the upgrade (`NotFound`); grant reaper image `0.5.2@sha256:5550a00a…`; no drift | PASS |
| V4 | production-debug `test-access-guard.sh` 45/45, `test-operator-guard.sh` 44/44, `test-grant-reaper.sh` (kept 1, reaped 2) | PASS |
| V5 | Incident session `SIM-20261205-12` on the 0.5.2 digest: all three containers on `5550a00a`, the AI's out-of-scope read refused and its diagnosis recorded, metrics scraped, evidence check complete | PASS |
| V6 | On-demand pod (`k8s/debug-pod.yaml`, 0.5.2 by digest): container stopped with `crictl stop`, exit 137, restarted and Ready; HelmRelease still Ready alongside it; pod deleted after | PASS |

## Mistake during the change

The pull request was first opened as #43 without `--base main`, so it
targeted the default branch, `development`, and was merged there at
13:33:26Z. Flux applies `main`, so nothing reached the cluster. The same
commits were merged to `main` as #44, and `main` was then merged into
`development` as [CHG-2026-11-30-branch-protection](CHG-2026-11-30-branch-protection.md)
describes.

## Backout

Revert this pull request: Flux installs 0.5.1 again and recreates the
standing pod.
