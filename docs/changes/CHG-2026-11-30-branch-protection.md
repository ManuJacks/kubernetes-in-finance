# CHG-2026-11-30: Protect `main` in both repositories

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Standard |
| Related records | [Platform assurance](../assurance/PLATFORM_ASSURANCE.md) (separation of duties); [error budget policy](../observability/error-budget-policy.md#decisions-made-under-this-policy), decision 1 |
| Configuration items | GitHub branch protection on `main`: `ManuJacks/kubernetes-in-finance` and `ManuJacks/production-debug` |
| Implemented by | `gh api -X PUT repos/<repo>/branches/main/protection` |
| Risk | **Low.** Nothing on the cluster or host. A required check that is renamed or stops reporting blocks every merge until the protection is updated |
| Error budget at approval | **Exhausted**, −21.5 min, 77.7 counted hours. Allowed under freeze exception 3: off the API path, undone in one call |
| Status | **Implemented 2026-11-30 04:43Z**, at the platform owner's request |

## What `main` now requires

| Setting | Value | Why |
|---|---|---|
| Pull request | Required; **0 approvals** | No direct pushes. GitHub does not let an author approve their own pull request, and there is one maintainer, so a required approval would block every merge |
| Required checks, branch up to date (`strict`) | kif: the 5 CI jobs (Ansible lint and syntax, Prometheus config and rule tests, Secret scan, ShellCheck and tests, Terraform format and validate). production-debug: the 6 `ci.yml` jobs (Automated Security, MCP & Operational Tests; End-to-end incident demo (kind); governance-changelog; lint-python; lint-shell; security-gitleaks) | A red or stale branch cannot merge |
| Enforce for administrators | On | The owner is bound too. Without it, protection is a suggestion |
| Force pushes, deletion | Blocked | History on `main` is evidence: change records and ADRs point at it |
| Conversations resolved | Required | Review comments cannot be skipped |

`development` stays unprotected: `main` is merged into it after each merge.

Since Flux applies `main` to the cluster (CHG-2026-11-30-flux-gitops),
this protection is also the cluster's change control: only reviewed,
passing commits reach it.

## Verification

| # | Check | Result |
|---|---|---|
| V1 | `gh api` returns the settings above for both repositories | PASS |
| V2 | Direct push of an empty commit to kif `main` | **Rejected**: `GH006: Protected branch update failed ... Changes must be made through a pull request ... 5 of 5 required status checks are expected`; `origin/main` unchanged at `dc28252` |
| V3 | PR #24 while CI was running | `mergeStateStatus: BLOCKED` |
| V4 | After #27 merged, `Image supply chain` added to kif `main`'s required checks (6 in total) | PASS |
| V5 | 2026-12-05 21:45 UTC, at the owner's request: `Change record in the same pull request` (from #39) added to kif `main`'s required checks (7 in total). `gh api .../required_status_checks` lists all 7, `strict: true`; open PRs #42, #51 and #52 pass it | PASS |

## Not covered

- **Two-person review.** One maintainer cannot have a second reviewer.
  The protection proves the checks ran and that changes were reviewable,
  not that a second person reviewed them.
- **The Vault, Ansible and host steps** run with the operator's own
  credentials, outside GitHub.

## Backout

`gh api -X DELETE repos/<repo>/branches/main/protection`.
