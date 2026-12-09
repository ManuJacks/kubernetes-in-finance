# CHG-2026-12-05: reference ledger workload, built and tested in CI (not deployed)

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [Roadmap section 8](../architecture/roadmap.md) (financial reference workload); [platform assurance](../assurance/PLATFORM_ASSURANCE.md) ("Reference transaction workload", Not started); [ADR-013](../decisions/ADR-013-tenant-persistent-storage.md) (storage: option A accepted, not installed); [ADR-012](../decisions/ADR-012-image-verification.md); [error budget policy](../observability/error-budget-policy.md) |
| Configuration items | `workloads/ledger/` (application, Dockerfile, manifests); `tests/test_ledger.py`; `scripts/ledger-smoke.sh`; CI job `ledger` |
| Implemented by | CI only. **Nothing is applied to the cluster** |
| Risk | None to the platform: no cluster or host change. Flux does not reference `workloads/` |
| Error budget at approval | **Exhausted**, −97.2 min, 107.3 counted hours (2026-12-05 10:20Z). Allowed under freeze exception 3: repository and CI only, off the API path; nothing to back out on the platform |
| Requested by | Platform owner, 2026-12-05 ("do all 4": priority 4, the reference transaction workload); prepared by Claude |
| Status | **Implemented in CI.** Merged by the platform owner on 2026-12-05. Deployment waits on the error budget and a signed release (below) |

## Justification

The repository is called *Kubernetes in Finance*, but it ran no financial
workload. The roadmap's section 8 asks for idempotent requests, no duplicate
processing, integrity through retries and failures, and an auditable
history. Those are the properties a regulator asks about, and none had
evidence.

## What was built

`workloads/ledger/app/ledger.py`: one file, Python standard library and
SQLite. It used 14–15 MiB in the container after 201 transfers (`docker
stats`, 2026-12-05), under a 64 MiB limit.

| Property | How | Evidence (`tests/test_ledger.py`, run in CI) |
|---|---|---|
| Idempotent | `Idempotency-Key` header, stored in the same transaction as the transfer. A retry with the same key and body returns the original response (200); the same key with a different body returns 409 | `test_retry_with_the_same_key_replays_and_moves_nothing`, `test_same_key_with_a_different_request_is_refused` |
| No lost or doubled transfer across a crash | WAL with `synchronous=FULL`. The balance updates, the transfer, its idempotency record and its audit entry commit together or not at all | **`test_no_transfer_is_lost_or_doubled_across_a_kill_9`**: 400 transfers from 8 concurrent clients. The server is killed with SIGKILL after the 50th commit and restarted. Every client retries until it gets an answer, then replays every request once more. Result: exactly 400 transfers, every replay a 200 with the same transfer id, the total unchanged, the audit chain valid with 403 entries |
| Conserving | Double entry; `CHECK (balance >= 0)`; insufficient funds is 422 | `test_transfer_moves_money_and_conserves_the_total`; nine invalid requests that each leave totals and audit unchanged |
| Auditable, tamper-evident | Append-only audit table. Each entry stores the SHA-256 of the previous hash and its own event. `GET /audit/verify` recomputes the chain | `test_audit_chain_detects_an_edited_entry` (finds the edited sequence number), `test_audit_chain_detects_a_deleted_entry` |
| Runs as the manifest runs it | `Dockerfile` (`python:3.13-slim` by digest, uid 65532); the manifest adds a read-only root, no capabilities and a 64 MiB limit | CI job `ledger` (`scripts/ledger-smoke.sh`): builds the image and runs it with those restrictions and a volume. Checks transfer 201, replay 200 with the same transfer, a reused key with a new body 409, totals, the audit chain, and that the data survives a container restart |

## What this does not claim

- **It is not deployed.** The cluster has no StorageClass. A ledger whose
  data dies with its pod would undercut the durability it is meant to show.
  [ADR-013](../decisions/ADR-013-tenant-persistent-storage.md) sets out the
  options. The owner accepted option A, local-path, on 2026-12-05; it is not
  installed yet.
- **Durability is shown against a process crash, not a node or disk
  crash.** A SIGKILL tests SQLite's commit protocol. It does not test power
  loss, where the disk's write cache matters.
- **The hash chain detects tampering. It does not prevent it.** Anyone who
  can write the database can rewrite the whole chain. Preventing that needs
  the head hash published somewhere the writer cannot change (for example,
  signed into the audit log of another system). Not built.
- **One writer.** One replica with `Recreate`; no high availability. That is
  a stated design limit, not a defect.
- **No authentication.** Network policy limits callers to the tenant's own
  namespace. Per-caller identity would be the next step.

## To deploy (owner decisions, in this order)

Prepared on 2026-12-08 as three change records, applied in sequence after
the freeze: [storage](CHG-2026-12-08-local-path-storage.md),
[signed release](CHG-2026-12-08-ledger-signed-release.md),
[deploy and drill](CHG-2026-12-08-ledger-deploy.md).

1. The error budget at least Low (projected around 2026-12-29). The host
   memory budget is decided (2026-12-05,
   [capacity model](../architecture/capacity-model.md)).
2. ~~ADR-013: choose the storage option.~~ Done 2026-12-05: option A,
   local-path. Installing it is its own change, after step 1.
3. A signed release of the image (`publish-container.yml` on a `vX.Y.Z`
   tag, as ADR-012 trusts), and the digest put in
   `workloads/ledger/k8s/ledger.yaml` in place of the `unreleased` tag,
   which admission refuses.
4. Then a cluster drill: delete the pod mid-load and drain its node, with
   the same assertions as the CI test.

## Rollback

Revert the merge. Nothing on the platform changes.
