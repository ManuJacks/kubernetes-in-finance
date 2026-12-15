# ADR-012: Tenant namespaces run only signed images, pinned by digest

- **Status:** Accepted 2026-11-30. Applied by
  [CHG-2026-11-30-image-verification](../changes/CHG-2026-11-30-image-verification.md):
  warn mode from 05:00Z, **enforce** from 12:46Z after a clean warn period
  ([error budget policy](../observability/error-budget-policy.md#during-a-freeze-exhausted))
- **Scope:** namespaces labelled `policy.sigstore.dev/include: "true"`:
  every `app-*` tenant (ADR-010)

## Context

Tenants ran `nginxinc/nginx-unprivileged:1.27-alpine` by tag: unsigned,
3 critical and 72 high vulnerabilities that had fixes (Trivy, 2026-11-30).
production-debug signs its releases with cosign and attaches an SBOM, but
nothing on the cluster checked a signature, and nothing in CI scanned the
images the platform runs.

## Decision

### On the cluster: sigstore policy-controller

- **One webhook** (policy-controller v0.13.1, chart 0.10.8), 25 MiB in use,
  limit 192 MiB. Only opted-in namespaces are affected, so the platform
  namespaces keep working if it is down.
- **Trust is keyless and per publisher** (`kubernetes/supply-chain/cluster-image-policies.yaml`):
  - `cgr.dev/chainguard/**` must be signed by Chainguard's release
    workflow (`chainguard-images/images/.github/workflows/release.yaml@refs/heads/main`).
  - `ghcr.io/manujacks/**` must be signed by a `publish-container.yml`
    run on a `vX.Y.Z` tag of production-debug or this repository.
  - Both use GitHub's OIDC issuer, with Fulcio certificates logged in
    Rekor. No signing keys exist anywhere to lose or rotate.
- **Tags are resolved to digests at admission**, and the digest is what is
  verified, so a moved tag can't swap the image under a running policy.
- **Images no policy matches** are refused (`no-match-policy: deny`), like
  unsigned ones.
- **Network:** the webhook may reach only the API, the trusted registries
  (cgr.dev and its one blob bucket, ghcr.io), Docker Hub for lookups, and
  Sigstore's TUF CDN and Rekor. Any other registry is unreachable, so its
  images can't be verified and are rejected (fail closed).
- **Flux** applies it (`kif-supply-chain`) before tenants. Objects the
  controller writes itself (its certificate, CA bundle and compiled
  config) are created once and never overwritten (`ssa: IfNotPresent`).

### In CI: the image gate

`scripts/supply-chain/images.txt` lists every image tenants and drills
use. The `Image supply chain` job (`scripts/supply-chain/verify-images.sh`)
checks four things for each one:

- it's pinned by digest
- its signature matches the identity the cluster trusts (the same strings,
  tested)
- it has no fixed HIGH or CRITICAL vulnerabilities, unless it has a dated
  exemption
- every image the tenant files and drill scripts use is in the list
  (`tests/test_supply_chain.py`)

### The sample workload

Tenants' `web` moves to `cgr.dev/chainguard/nginx` by digest: signed,
0 fixed HIGH/CRITICAL, non-root 65532, no shell. The drills' attacker and
Vault smoke test move to `cgr.dev/chainguard/curl` (shell variant) by digest.

## Exemptions

| ID | Image | Until | Why accepted |
|---|---|---|---|
| SC-1 | `ghcr.io/manujacks/production-debug@sha256:5550a00a…` (v0.5.2, the image Flux deploys in `debug-system`) | 2027-01-15 | Signed by its tagged release, but **22 critical and 480 high fixed vulnerabilities** (scan 2026-12-15): 18 high in the Debian base, 5 in Python packages, the rest in the bundled Go tools (k9s, kubectl-tree, curlie, helm, grpcurl, stern, kubectx, kubens, kubectl-neat, crictl, kubectl, etcdctl, etcdutl). It runs in `debug-system`, not in tenants; the drill dry-runs it as its signed release. Fix: production-debug v0.5.3 with current tool versions and base, rehearsed on its digest, deployed after the freeze, then this row is removed. The test fails after the date. Renewed 2026-12-15 by the platform owner (risk accepted; [CHG-2026-12-15](../changes/CHG-2026-12-15-sc1-running-image.md)). First granted 2026-11-30 for v0.2.0 (22 critical, 466 high) until 2026-12-14; that entry named v0.2.0 while v0.5.2 ran, so the running image was never scanned |

## Alternatives considered

- **Kyverno `verifyImages`.** Rejected earlier for memory: four
  controllers, several hundred MiB.
- **A ValidatingAdmissionPolicy requiring digests and a registry
  allowlist.** It's cheap, but it can't check a signature. Anyone able to
  push to an allowed registry would pass.
- **Mirroring upstream images into GHCR and signing them ourselves.** That
  needs a mirror pipeline, and the user to make GHCR packages public.
  Chainguard images are already signed.

## Consequences

- A tenant team can't run an arbitrary image once enforcement is on. A
  new image is a pull request to `images.txt` and must pass the gate.
- Images move only by a pull request that changes the digest. Nothing pulls
  `:latest` silently. Updates are manual for now (no image automation
  controller).
- **Not covered:** platform namespaces (kube-system, flux-system,
  cosign-system, debug-system) are not opted in. Their images come from
  Ansible, Helm and Flux manifests and are not verified at admission.
  There is no SBOM check at admission. CI scans, but the cluster doesn't
  rescan running images when new CVEs are published.
