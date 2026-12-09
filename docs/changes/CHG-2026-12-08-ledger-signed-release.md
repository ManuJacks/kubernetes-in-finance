# CHG-2026-12-08: a signed release of the reference ledger image (ADR-012)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied. **Prepared during the freeze; applied after it.**

| Field | Value |
|---|---|
| Type | Normal |
| Sequence | **2 of 3.** After [CHG-2026-12-08-local-path-storage](CHG-2026-12-08-local-path-storage.md) is complete; before [CHG-2026-12-08-ledger-deploy](CHG-2026-12-08-ledger-deploy.md) |
| Related records | [ADR-012](../decisions/ADR-012-image-verification.md); [CHG-2026-12-05-reference-ledger](CHG-2026-12-05-reference-ledger.md) (deploy step 3); production-debug's `publish-container.yml`, the model for this one |
| Configuration items | New `.github/workflows/publish-container.yml`; the repository's first tag (`v0.1.0`); the GHCR package `ghcr.io/manujacks/kif-ledger`; `workloads/ledger/k8s/ledger.yaml` (image digest); tests |
| Implemented by | The platform owner: merge the workflow, push the tag, make the package public. Nothing reaches the cluster in this change |
| Risk | **Low.** Repository, CI and registry only. The cluster is untouched until CHG 3 |
| Error budget at approval | At preparation: **Exhausted**, −98.6 min, 105.1 counted hours (2026-12-09 01:47Z). Prepared under freeze exception 3: this pull request changes only the change record. **Applied only at Low or Healthy**, after CHG 1; this row is restated then |
| Requested by | Platform owner, 2026-12-08; prepared by Claude |
| Status | **Prepared. Waiting for CHG 1 to complete, and for CHG 3's backup decision** (it decides what goes into the image) |

## Justification

Tenant namespaces run only images signed by a `publish-container.yml`
workflow from a `vX.Y.Z` tag of production-debug or kubernetes-in-finance
(`kubernetes/supply-chain/cluster-image-policies.yaml`, mode enforce). The
ledger's manifest still says `kif-ledger:unreleased`, which admission
refuses. **This repository has no `publish-container.yml` yet**, so the
trusted identity exists in the policy but nothing can produce it.

## Design

A release workflow like production-debug's, built for one image:

| Step | As production-debug | Notes |
|---|---|---|
| Trigger | `push: tags: ['v*.*.*']` | The policy's subject requires exactly this workflow file and a `vX.Y.Z` tag |
| Permissions | `contents: read`, `packages: write`, `id-token: write`, `attestations: write` | Nothing else |
| Build | `docker/build-push-action` from `workloads/ledger/Dockerfile`, `linux/amd64` only (every node is amd64) | Base image already pinned by digest |
| Sign | `cosign sign --yes <image>@<digest>`, keyless | The signature the cluster checks |
| SBOM | CycloneDX, as a signed attestation (`cosign attest --type cyclonedx`) | As production-debug 0.5.x |
| Provenance | `actions/attest-build-provenance` | `gh attestation verify` |
| Actions | Pinned by commit SHA | As the rest of CI |

**What goes into the image besides the 2026-12-05 code** (each with its
CI tests, in the same pull request as the workflow):

- a drill client entry point, taken from the CI kill test, so CHG 3's drill
  can run its load from inside the tenant namespace with an admitted image;
- `GET /backup`, **only if** the owner chooses option A in CHG 3.

**Versioning.** This is the repository's first tag. `v0.1.0` means "the
first release of the ledger image"; the repository has no other release
artefact. A later release is a new tag and a new digest in the manifest.

**Registry visibility.** A new GHCR package is **private** by default. The
cluster pulls without credentials, and the policy controller fetches the
signature the same way, so the owner makes `kif-ledger` public once, in the
package settings. That is the only manual step outside Git.

## Implementation

1. Gate: CHG 1 complete (all its tests passed); budget at Low or Healthy.
2. Pull request: the workflow, its tests, and this record set to
   *Approved*. CI checks the workflow (pinned actions, permissions, the
   file name the policy trusts).
3. After merge: `git tag -s v0.1.0 && git push origin v0.1.0` (or an
   unsigned tag if no tag key is set up). The workflow runs.
4. Make the GHCR package `kif-ledger` public.
5. Rehearse before the cluster sees it (the release rule this project keeps):
   run the exact digest with `docker run --read-only --cap-drop ALL
   --user 65532 -v ...:/data` and repeat `scripts/ledger-smoke.sh`'s checks
   against it.
6. A second pull request puts the digest into `ledger.yaml`, still
   **not referenced by Flux** (CHG 3 does that).

## Test plan

| # | Test | Pass when |
|---|---|---|
| R1 | CI: the workflow's actions are pinned by SHA; its permissions are exactly the four above; its path matches the policy's `subjectRegExp` (a test reads both files) | CI green |
| R2 | The tag's workflow run | Green; image, signature, SBOM attestation and provenance published |
| R3 | `cosign verify ghcr.io/manujacks/kif-ledger@<digest> --certificate-oidc-issuer https://token.actions.githubusercontent.com --certificate-identity-regexp '<the policy subjectRegExp>'` from the host, without logging in | Verified: proves the package is public and the identity matches |
| R4 | `gh attestation verify oci://ghcr.io/manujacks/kif-ledger@<digest> -R ManuJacks/kubernetes-in-finance` | Verified |
| R5 | The rehearsal in step 5 | Every smoke check passes on the released digest |
| R6 | `kubectl apply --dry-run=server` of a pod with that digest in `app-team-a` | Admitted (signature accepted); the same pod with `:unreleased` is refused |

## Backout

Nothing on the cluster to undo. A bad release is superseded by the next
tag; delete the package version if it must not be used, and revert the
digest change.
