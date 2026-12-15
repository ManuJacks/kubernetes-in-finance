# CHG-2026-12-15: exemption SC-1 names the running production-debug image

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (risk acceptance renewed, with a test) |
| Related records | [ADR-012](../decisions/ADR-012-image-verification.md) (SC-1 row); [CHG-2026-11-30-image-verification](CHG-2026-11-30-image-verification.md) (SC-1 first granted); [platform assurance](../assurance/PLATFORM_ASSURANCE.md) (action 2) |
| Configuration items | `scripts/supply-chain/images.txt`; `scripts/drills/image-verification.sh` (`RELEASE`); `tests/test_supply_chain.py` (new test) |
| Implemented by | Merge only. No cluster object changes: the list and the test run in CI, and the drill only dry-runs |
| Risk | **Low** for the change itself. The risk accepted is the running image's: 22 critical and 480 high fixed vulnerabilities in `debug-system`, as before this change, now recorded against the right image |
| Error budget at approval | By the records **Exhausted** until at least 2026-12-31 ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)). Allowed under freeze exception 3: nothing in the cluster changes, off the API path, undone by reverting |
| Risk accepted by | Platform owner, 2026-12-15 ("I agree with above recommendations"): renew SC-1 to about 2027-01-15 on the v0.5.2 digest; fix it with production-debug v0.5.3 after the freeze; add a test that deployed images are listed. Prepared by Claude, which does not accept risk |
| Status | **Built.** Applied when merged |

## Justification

SC-1 ended on 2026-12-14 and the supply-chain test failed on every pull
request from 2026-12-15, as designed. Looking at it showed two things:

1. **The exemption named the wrong image.** It listed production-debug
   v0.2.0 (`188d56d5…`), which the drill dry-runs. Flux runs v0.5.2
   (`5550a00a…`, `kubernetes/production-debug/helmrelease.yaml`). No test
   tied the two, so the running image had never been through the CI gate.
2. **The fix SC-1 named would not fix it.** The CI gate on v0.5.2
   (2026-12-15): signature PASS (`manujacks-release`), scan FAIL, 502 fixed
   HIGH/CRITICAL. Only 18 are in the Debian base; 5 are in Python packages;
   479 are in the bundled Go tools, built against old Go and library
   versions. A patched base alone clears 18.

## Design

- `images.txt` lists v0.5.2 instead of v0.2.0, `exempt-until=2027-01-15:SC-1`.
- The drill's signed-release case dry-runs v0.5.2, so one exempt image
  serves both.
- New test `test_images_flux_deploys_in_platform_namespaces_are_listed`:
  every HelmRelease with a pinned image digest must have that image in the
  list. Mutation: putting v0.2.0 back fails it (and the drill test).
- The ADR-012 row records the corrected cause, the counts, the owner's
  renewal and the history.

## Test plan

| # | Test | Pass when |
|---|---|---|
| S1 | `pytest tests/test_supply_chain.py`; mutation with the v0.2.0 digest | 8 passed; mutation fails 2 |
| S2 | Server dry-run of a restricted pod with v0.5.2 in `app-team-a`, and the drill's unsigned image as a control | v0.5.2 admitted; unsigned denied by `policy.sigstore.dev` |
| S3 | CI on the pull request, including the image gate | Green |

## Follow-up (not in this change)

production-debug v0.5.3: current versions of every bundled tool and the
base image, the CI gate run on it with no exemption, a live rehearsal on the
exact released digest, deployed after the freeze under its own CHG. Then
the SC-1 row and the exemption are removed, and the drill's `RELEASE`
moves to v0.5.3. Due before 2027-01-15.

## Backout

Revert. The test then fails again on the expired date.

## Results (2026-12-15)

| # | Result |
|---|---|
| S1 | 8 passed. With the v0.2.0 digest: 2 failed (the new test and the drill test) |
| S2 | v0.5.2 `pod/sc1-check` admitted (dry run); `nginx-unprivileged:1.27-alpine` denied: "no matching policies" |
| S3 | See the pull request |
