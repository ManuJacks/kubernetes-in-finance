# CHG-2026-12-08: local-path storage for tenant workloads (ADR-013)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied. **Prepared during the freeze; applied after it.**

| Field | Value |
|---|---|
| Type | Normal |
| Sequence | **1 of 3.** Then [CHG-2026-12-08-ledger-signed-release](CHG-2026-12-08-ledger-signed-release.md), then [CHG-2026-12-08-ledger-deploy](CHG-2026-12-08-ledger-deploy.md). One change in flight at a time, as the budget policy requires at Low |
| Related records | [ADR-013](../decisions/ADR-013-tenant-persistent-storage.md) (option A accepted 2026-12-05); [CHG-2026-12-05-reference-ledger](CHG-2026-12-05-reference-ledger.md); [capacity model](../architecture/capacity-model.md) |
| Configuration items | New `kubernetes/storage/` (namespace `local-path-storage`, local-path-provisioner pinned by digest, StorageClass `local-path`, NetworkPolicy); a Flux Kustomization `kif-storage` in `kubernetes/flux/sync.yaml`; tenant quotas (`kubernetes/tenants/*.yaml`, `scripts/onboard-tenant.py` SIZES); tests |
| Implemented by | Flux, from `main`, when the pull request merges. Nothing to run by hand |
| Risk | **Low.** One pod (~10 MiB) on a worker and a cluster-scoped StorageClass that is **not** the default, so no existing or future claim uses it unless it names it. Nothing on the API path. Main risk: a volume has no size limit (below) |
| Error budget at approval | At preparation: **Exhausted**, −98.6 min, 105.1 counted hours (2026-12-09 01:47Z). Prepared under freeze exception 3: this pull request changes only the change record; nothing is applied. **Applied only at Low or Healthy:** this row is restated with the state on the day of the pull request that installs it |
| Requested by | Platform owner, 2026-12-08 ("prepare the change records now, but let's wait until after the freeze"); prepared by Claude |
| Status | **Prepared. Waiting for the error budget to reach Low** (projected 2026-12-29 to 2026-12-31) |

## Justification

The reference ledger needs its data to outlive its pod
([CHG-2026-12-05-reference-ledger](CHG-2026-12-05-reference-ledger.md):
"a ledger whose data dies with its pod would undercut the durability it is
meant to show"). The cluster has no StorageClass. ADR-013 chose
local-path-provisioner on 2026-12-05, to be applied once the budget is at
least Low. The ledger is the only consumer, so there is no reason to
install it sooner.

## Design

| Item | Choice | Why |
|---|---|---|
| Version | Newest local-path-provisioner release at least two weeks old on the day, image and helper image pinned by digest | As every other image here |
| Install | Plain manifests under `kubernetes/storage/`, applied by a new Flux Kustomization `kif-storage` (after `kif-network-policy`; `kif-tenants` depends on it) | Same path as everything else; Flux puts back hand edits |
| StorageClass | `local-path`, **not default**; `reclaimPolicy: Delete`, `volumeBindingMode: WaitForFirstConsumer` | A default class changes what every claim does, cluster-wide, which the SLO cannot see. Non-default means only a claim that names it is affected. WaitForFirstConsumer puts the volume on the node the pod is scheduled to |
| Data path | `/opt/local-path-provisioner` on each worker's root disk; workers only (node selector and path map) | Control planes are on the API path and hold etcd |
| Namespace | `local-path-storage`, Pod Security `privileged` | The helper pods that create and delete volume directories mount `hostPath`. Nothing else runs there, and tenants cannot reach it |
| Network | Default deny stays; one policy allows the provisioner egress to the API server only. The helper pods need no network | ADR-008 |
| Image policy | Not a tenant namespace, so not under ADR-012's tenant opt-in; images pinned by digest | As kube-system and flux-system |
| Tenant quotas | Add `requests.storage` and `persistentvolumeclaims` to each preset (small: 2Gi, 2 claims) | Today the quotas do not mention storage, so a tenant could claim any amount |

**Known limits** (ADR-013, recorded):

- **No size limit on disk.** local-path is a `hostPath` directory, so the
  requested size is not enforced: a workload can fill the worker's root disk
  (19 GiB; 5.7 and 6.3 GiB free on 2026-12-08). `NodeDiskSpaceLow` and
  `NodeDiskSpaceFullWithin24h` (tickets, renamed and added by
  CHG-2026-12-23-disk-alerts-wake-grace) and `NodeDiskSpaceCritical` (page) already watch it. The quota
  limits what is *requested*, not what is used.
- **A volume lives on one worker.** A pod whose node is lost cannot start
  elsewhere, and `08-replace-worker.yml` deletes that worker's volumes. ADR-013
  names the ledger's own backup as the recovery; it is **not built yet**,
  and [CHG 3](CHG-2026-12-08-ledger-deploy.md) asks the owner to choose
  how it works before the ledger is deployed.
- **`reclaimPolicy: Delete`**: deleting the claim deletes the data. For the
  ledger, the claim lives in Git and Flux prunes it only if it is removed
  from Git.

## Implementation

1. Check the gate: the budget at **Low** or **Healthy**, and no other change
   in flight. Restate the budget row above.
2. Choose the release, pin both images by digest, write
   `kubernetes/storage/`, the Flux Kustomization, and the quota changes, in
   one pull request with this record set to *Approved*.
3. Before merging, `kubectl apply --dry-run=server -k kubernetes/storage`.
4. Merge. Flux applies it within 5 minutes:
   `flux get kustomizations kif-storage` → Ready.

## Test plan

| # | Test | Pass when |
|---|---|---|
| L1 | CI: kustomize builds; images pinned by digest; the StorageClass has no `is-default-class` annotation (a test keeps it that way); the namespace's only allowed egress is the API server; every tenant quota limits storage and claim count | CI green |
| L2 | After Flux applies: `kubectl get sc` | `local-path`, not marked `(default)`; provisioner pod Running on a worker, under 32 MiB |
| L3 | A test claim and pod in a scratch namespace: write a file, delete the pod, start it again | The file is still there; the volume directory is on the pod's worker |
| L4 | Delete the test claim | The directory is removed from the worker |
| L5 | A claim with no StorageClass | Stays Pending (no default class), as designed |
| L6 | The API SLO and alerts over the next hour | No new failures; no new alerts |

## Backout

Revert the pull request: Flux prunes the namespace, the provisioner and the
StorageClass. Do this only while no tenant claim uses the class; otherwise
delete those claims first (their data is lost, so back it up).
