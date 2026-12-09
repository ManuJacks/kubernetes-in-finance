# CHG-2026-12-08: deploy the reference ledger, and its cluster drill

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied. **Prepared during the freeze; applied after it.**

| Field | Value |
|---|---|
| Type | Normal |
| Sequence | **3 of 3.** After [CHG-2026-12-08-local-path-storage](CHG-2026-12-08-local-path-storage.md) and [CHG-2026-12-08-ledger-signed-release](CHG-2026-12-08-ledger-signed-release.md) are complete |
| Related records | [CHG-2026-12-05-reference-ledger](CHG-2026-12-05-reference-ledger.md) (deploy steps 4 and on); [ADR-013](../decisions/ADR-013-tenant-persistent-storage.md); [roadmap section 8](../architecture/roadmap.md) |
| Configuration items | The ledger manifests move to `kubernetes/workloads/ledger/` (Flux only fetches `kubernetes/`); a Flux Kustomization `kif-workloads` (after `kif-tenants` and `kif-storage`); the claim names `storageClassName: local-path`; the backup chosen below; tests |
| Implemented by | Flux, from `main`. The drill is run by the platform owner |
| Risk | **Low.** One pod, 32 MiB requested (64 MiB limit) in `app-team-a`, whose quota has room (16 of 128 MiB requested on 2026-12-08). Off the API path. The drill restarts one worker's ledger pod and cordons that worker |
| Error budget at approval | At preparation: **Exhausted**, −98.6 min, 105.1 counted hours (2026-12-09 01:47Z). Prepared under freeze exception 3: this pull request changes only the change record. **Applied only at Low or Healthy.** The drill is a planned disruptive exercise: at Low it runs only if its expected cost fits in what is left. Its expected API cost is zero (it touches no part of the API path); this row is restated then |
| Requested by | Platform owner, 2026-12-08; prepared by Claude |
| Status | **Prepared. Waiting for CHG 1 and CHG 2, and for the backup decision below** |

## Justification

The roadmap's section 8 item "deploy a representative transaction-processing
service" is the one still open. The ledger's properties are proven in CI
(including 400 transfers across a SIGKILL); this change shows them on the
cluster, under the platform's real controls: admission, image verification,
network policy, quota, and storage.

## Decision needed before this change: the backup

ADR-013 accepted that a volume lives on one worker, and named "the ledger's
own backup" as the recovery when a worker is lost. **That backup was never
built**: the ledger has no backup path today. Constraints: `app-team-a` runs
Pod Security `restricted`, which forbids NFS and `hostPath` volumes, so a
tenant pod cannot write to the host's backup store directly. A local-path
volume can only be mounted on its own worker.

| Option | How | For | Against |
|---|---|---|---|
| **A. Pull from the host** | The ledger serves `GET /backup`: a consistent copy made with SQLite's online backup API. A host timer fetches it hourly through the API server's service proxy, with a ServiceAccount allowed only `get services/proxy` on `ledger` (the Prometheus scraper's pattern), and keeps copies on the host's backup disk beside etcd's | No new privilege in the tenant; the copy leaves the worker; same store and USB rotation as etcd; testable in CI | A new endpoint, so the image is rebuilt (part of CHG 2); the endpoint must be reachable only through that path (network policy already limits callers to the namespace) |
| B. Second claim on another worker | A CronJob copies to a second local-path claim | Stays in-cluster | Both claims are on the same physical disk (one host), and a pod cannot mount two local-path claims on different workers |
| C. Accept no backup | State that a lost worker loses the ledger | Nothing to build | Contradicts ADR-013's stated recovery and the ledger's purpose |

**Recommended: A.** If chosen, `GET /backup` and its tests go into the image
released by CHG 2, and the host timer and its staleness alert into this
change. The owner decides; the choice is recorded here.

## Design

- **Flux.** `kubernetes/workloads/ledger/` with a kustomization; a new
  Kustomization `kif-workloads` depends on `kif-tenants` and `kif-storage`,
  so the namespace, quota, network baseline and StorageClass exist first.
- **Manifest changes.** The claim names `storageClassName: local-path`
  (there is no default class, by design). The image is the CHG 2 digest.
  Everything else is as reviewed on 2026-12-05: one replica, `Recreate`,
  read-only root, no capabilities, uid 65532, ingress only from the same
  namespace.
- **Drill client.** The drill runs its load from a Job in `app-team-a`,
  which the network policy allows, using the ledger image itself (signed,
  so admitted) with a client entry point taken from the CI kill test. It
  is added to the image in CHG 2.

## Implementation

1. Gate: CHG 1 and CHG 2 complete; the backup decided; budget at Low or
   Healthy, nothing else in flight. Restate the budget row.
2. Pull request: move the manifests, add `kif-workloads`, the backup (if
   A), tests, this record set to *Approved*. Dry-run the manifests on the
   server before merging.
3. Merge. Flux applies it: `flux get kustomizations kif-workloads` → Ready;
   the pod Running; the claim Bound on one worker.
4. Run the drill below. Record the results here and tick roadmap section 8
   only for what the drill showed.

## Test plan

| # | Test | Pass when |
|---|---|---|
| D0 | CI: the manifests build; the claim names `local-path`; the image is a digest, not a tag; `kif-workloads` depends on `kif-tenants` and `kif-storage`; the ledger's CI tests still pass | CI green |
| D1 | Smoke on the cluster, from a Job: a transfer (201), its replay (200, same id), the same key with a new body (409), totals, `/audit/verify` | All as in CI |
| D2 | **Pod killed under load.** The drill Job sends 400 transfers from 8 clients with retries; after about 50 commits, `kubectl delete pod --grace-period=0 --force` on the ledger. The Deployment starts a new pod on the same worker (the volume is pinned there) | Exactly 400 transfers; every replay returns the original transfer; totals unchanged; audit chain valid. Time to ready recorded |
| D3 | **The node limit, shown.** Cordon and drain the ledger's worker | The new pod stays **Pending** (its volume is on the drained worker): the documented ADR-013 limit, now observed. Uncordon: the pod returns with every transfer intact |
| D4 | Admission: the same Deployment with `:unreleased`, dry-run | Refused by the image policy |
| D5 | Network: a pod in `app-team-b` calls the ledger | Refused (network policy) |
| D6 | The backup, if A: one hourly copy on the host; restore it into a scratch ledger and run `/audit/verify` | Same totals, chain valid |
| D7 | The API SLO and alerts through the drill | No API failures; only the expected workload tickets during D3 |

## Backout

Revert the pull request: Flux prunes the ledger and its claim, which
**deletes the ledger's data** (`reclaimPolicy: Delete`). Take a backup
first if the data matters. CHG 1 and CHG 2 stay in place.
