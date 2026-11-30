# CHG-2026-11-30: Signed images only in tenant namespaces (warn mode first, then enforce)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-012](../decisions/ADR-012-image-verification.md); [ADR-010](../decisions/ADR-010-golden-path-onboarding.md); [error budget policy](../observability/error-budget-policy.md#decisions-made-under-this-policy), decision 3 |
| Configuration items | Namespace `cosign-system`; policy-controller webhook; ClusterImagePolicies `chainguard-images`, `manujacks-releases`; Flux Kustomization `kif-supply-chain`; tenant namespaces (opt-in label) and `web` image; drill and smoke-test images; CI job `Image supply chain` |
| Implemented by | Stage 1, by hand: `kubectl apply --server-side` of `kubernetes/supply-chain`. Stage 2, on merge: Flux (tenants opt in and roll `web`). Stage 3: a one-line pull request to `mode: enforce` and `no-match-policy: deny` |
| Risk | **Moderate.** A webhook with `failurePolicy: Fail` on pod creation in tenant namespaces: if it's down, tenant pods can't be created, though running pods keep running. Platform namespaces aren't opted in. Each tenant's `web` pod restarts once onto the new image |
| Error budget at approval | **Exhausted**, −21.5 min, 77.7 counted hours. Allowed under freeze exceptions 2 (security) and 3 (off the API path). **Starts in warn mode, as the freeze requires** |
| Pull request | [#27](https://github.com/ManuJacks/kubernetes-in-finance/pull/27) |
| Status | **All three stages implemented.** Stage 1 (webhook, policies) 2026-11-30 05:00:12Z by hand; stage 2 by Flux after the merge (`cdaab74`): tenants opted in, `web` rolled 05:17:58Z; stage 3 (**enforce**) 12:46:48Z, at the platform owner's request, after 7.5 hours in warn mode with no warning for any tenant pod |

## Verification and evidence

| # | Check | Result |
|---|---|---|
| V1 | Webhook Ready; the ClusterImagePolicies were admitted through its own validating webhook, so the API server reaches it through the ingress policy | PASS |
| V2 | `scripts/drills/image-verification.sh` (output below) | **VERIFIED** |
| V3 | CI gate on the real list: 3 Chainguard images signed and clean; production-debug signed, scan exempt (SC-1) | PASS |
| V4 | CI gate on a bad list (negative test): a tag, an unsigned image and a vulnerable signed image | All three FAIL, exit 1 |
| V5 | New `web` Deployment in a throwaway opted-in, restricted namespace | Rolled out, Ready, on the signed digest |
| V6 | New images live: tenant Vault smoke test (`app-team-c`: login, 404/403); production-debug Vault smoke test (200/403); compromised-workload drill | PASS, PASS, CONTAINED |
| V7 | After merge: `scripts/drills/tenant-onboarding.sh` for each tenant, including the opt-in label and the unsigned-image check | **ONBOARDED** for `app-team-a`, `-b`, `-c`; unsigned image "admitted with warning"; 0 webhook warnings for the real tenant pods |

Drill output, 2026-11-30, verbatim:

```text
Image verification drill, policy mode: warn

| Result | Check | Expected | Observed |
|---|---|---|---|
| PASS | Signed Chainguard image (digest) | admitted, no warning | admitted, no warning |
| PASS | Signed production-debug release (digest) | admitted, no warning | admitted, no warning |
| PASS | Tag resolved to a verified digest | digest | digest (cgr.dev/chainguard/nginx:latest@sha256:d239032a6d1b60f24b60dc3366fcd4130e27b1a8f6c0c112c234b88db09755b9) |
| PASS | Unsigned image | admitted with warning | admitted with warning (no matching policies: spec.containers[0].image) |
| PASS | Signed, but by the wrong identity (enforce) | rejected | rejected (failed policy: drill-wrong-signer: spec.containers[0].image) |

VERIFIED: only images with a trusted signature pass cleanly (mode: warn).
```

The wrong-signer rejection names the real signer:
`got subjects [https://github.com/fluxcd/gha-workflows/.github/workflows/controller-release.yaml@refs/tags/v0.11.0]`.

## Stage 3: enforce (2026-11-30)

| | |
|---|---|
| Change | Both ClusterImagePolicies `mode: enforce`; `no-match-policy: deny` |
| Error budget at approval | **Exhausted**, −20.9 min. Allowed under freeze exception 2 (security). The policy's condition for leaving warn mode was met: no unexpected warnings |
| Warn period | 05:17Z to 12:46Z: 0 warnings for tenant pods in the webhook log (the drills' deliberate unsigned probes excluded); every tenant pod on the signed digest |
| How it was applied | Following the tenant runbook's rule for live tests of a branch: `flux suspend kustomization kif-supply-chain`, `kubectl apply --server-side -k kubernetes/supply-chain`, drills, merge, `flux resume`. If the drills had failed, resuming Flux would have restored warn mode from `main` |

| # | Check | Result |
|---|---|---|
| E1 | `scripts/drills/image-verification.sh` in enforce mode (output below) | **VERIFIED** |
| E2 | A real pod created under enforce: `kubectl -n app-team-a rollout restart deploy/web` | Rolled out on the signed digest |
| E3 | `scripts/drills/tenant-onboarding.sh` for `app-team-a`, `-b`, `-c` | **ONBOARDED** ×3; "Unsigned image (policy mode: enforce): rejected" in each; Vault smoke test (signed curl) passes in `app-team-c` |

```text
Image verification drill, policy mode: enforce

| Result | Check | Expected | Observed |
|---|---|---|---|
| PASS | Signed Chainguard image (digest) | admitted, no warning | admitted, no warning |
| PASS | Signed production-debug release (digest) | admitted, no warning | admitted, no warning |
| PASS | Tag resolved to a verified digest | digest | digest (cgr.dev/chainguard/nginx:latest@sha256:d239032a6d1b60f24b60dc3366fcd4130e27b1a8f6c0c112c234b88db09755b9) |
| PASS | Unsigned image | rejected | rejected (no matching policies: spec.containers[0].image) |
| PASS | Signed, but by the wrong identity (enforce) | rejected | rejected (failed policy: drill-wrong-signer: spec.containers[0].image) |

VERIFIED: only images with a trusted signature pass cleanly (mode: enforce).
```

## Found during the change

1. **The first drill run failed 3 of 5 checks with webhook timeouts.**
   Hubble showed the webhook's egress dropped. cgr.dev serves blobs from
   one Cloudflare R2 bucket host, and the webhook resolves every tag to a
   digest, which needs Docker Hub too. The exact R2 host name and Docker
   Hub's three hosts were added. The wildcard `*.r2.cloudflarestorage.com`
   was rejected: it would open every R2 bucket.
2. **production-debug v0.2.0 has 22 critical and 466 high vulnerabilities
   that have fixes** (exemption SC-1, until 2026-12-14). The image is
   signed, so verification passes. The scan is what catches it.
3. Flux's and policy-controller's charts both ship objects that conflict
   with this platform's rules (an allow-all egress policy; a pod spec
   missing what Pod Security restricted requires). Both are patched in
   the kustomizations, not by editing the rendered files.

## Backout

Stage 2: revert the pull request (Flux removes the opt-in labels and rolls
`web` back). Stage 1: `kubectl delete -k kubernetes/supply-chain`, after
stage 2 is reverted. Deleting the webhook while namespaces are still
opted in would block pod creation in them until the webhook configuration
is gone too, and `delete -k` removes both.
