# ADR-013: Persistent storage for tenant workloads

- **Status:** **Accepted** 2026-12-05 by the platform owner: option A,
  local-path-provisioner. Proposed the same day, prepared by Claude.
  **Not installed yet:** it is applied after the error budget is at least Low.
  Prepared 2026-12-08 as [CHG-2026-12-08-local-path-storage](../changes/CHG-2026-12-08-local-path-storage.md)
  (non-default StorageClass). The ledger backup named below as the recovery
  is not built; [CHG-2026-12-08-ledger-deploy](../changes/CHG-2026-12-08-ledger-deploy.md) asks for that decision.
- **Scope:** tenant namespaces (`app-*`) that need data to outlive a pod

## Context

The cluster has **no StorageClass and no PersistentVolumes** (`kubectl get
sc,pv`, 2026-12-05). Every workload so far is stateless. The reference
ledger ([CHG-2026-12-05-reference-ledger](../changes/CHG-2026-12-05-reference-ledger.md))
is the first that is not: its point is that a committed transfer survives
a crash. Without a volume, a pod restart would lose the ledger.

Constraints:

- **Memory:** the host has about 2 GiB to spare, and it was exhausted on
  2026-12-01 ([INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md)).
  A storage system that runs its own pods per node (Longhorn, Rook-Ceph)
  is out of reach.
- **One host:** every VM shares one disk. Replicating across "nodes" adds
  copies on the same physical disk and protects nothing more
  ([PRB-2026-11-22-hypervisor-spof](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)).
- **Already present:** the host exports NFS (`/srv/k8s-etcd-backups`) to
  the control planes for etcd snapshots.
- **The error budget freeze:** a cluster-wide new component waits until the
  budget is at least Low.

## Options

| | Data survives | Survives node loss | Memory | New on the API path | Notes |
|---|---|---|---|---|---|
| **A. local-path-provisioner** (Rancher) | Pod restart, reschedule to the same node | No: the volume is on one worker's disk | ~10 MiB, one pod | No | Simplest. A worker rebuild (`08-replace-worker.yml`) loses its volumes |
| **B. NFS from the host** (csi-driver-nfs or nfs-subdir) | Pod restart, any node | Yes, every worker mounts the host | ~30–60 MiB | No | Reuses the existing NFS server. SQLite over NFS needs care: file locking must work, and the single writer must be guaranteed (Recreate) |
| **C. Static hostPath PV** | Pod restart on that node | No | 0 | No | No provisioner; manual. Fine for one demo, does not scale to tenants |
| **D. Longhorn / Rook-Ceph** | Yes, replicated | Yes, within one host | Hundreds of MiB | No | Does not fit the memory budget; replication within one disk is cosmetic |

## Proposal

**A, local-path-provisioner**, with node loss stated as a documented limit.
That matches the lab's honest boundary: one host, so a disk is a disk.
Recovery for a lost worker is then the ledger's own backup: a SQLite online
backup to the host NFS store, hourly, as with etcd.

B is the alternative if moving a stateful pod between workers matters more
than SQLite's NFS locking risk.

## Decision needed from the owner

1. A, B or another option.
2. When to apply it: after the budget is at least Low (projected around
   2026-12-29) and the host memory budget is decided.

## Decision

2026-12-05, platform owner: **option A**, as proposed, applied when the
error budget is at least Low (projected around 2026-12-29). The host memory
budget is decided ([capacity model](../architecture/capacity-model.md)).
local-path-provisioner's ~10 MiB fits inside the workers' 3 GiB, and the
platform VMs do not grow. Installing it needs its own change record: the
provisioner pinned by digest and applied through Flux, and the ledger's hourly
SQLite backup to the host NFS store.
