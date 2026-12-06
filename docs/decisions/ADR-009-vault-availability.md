# ADR-009: Vault availability: one node, single point of failure accepted

- **Status:** **Accepted** 2026-12-06 by the platform owner. Written by
  Claude.
- **Scope:** the availability of the secrets service in
  [ADR-007](ADR-007-external-vault-secrets-management.md)
- **Related:** [CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md)
  (auto-unseal, deferred), the [Vault restore drill](../runbooks/vault-restore-drill.md),
  the [DR plan](../dr/DR-PLAN-full-platform.md),
  [PRB-2026-11-22](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)
  (the host is a single point of failure)

## Context

Vault runs as one node with Shamir unseal, on the same host as every
cluster VM (ADR-007). Every restart leaves it sealed until the operator
enters 3 of 5 shares:

| When | What happened | Sealed for |
|---|---|---|
| 2026-11-27 | Host boot; nobody noticed (no alert yet) | About 4 h |
| 2026-11-29 | Full DR; Vault back only with the operator present | Part of the 60 min Vault RTO |
| 2026-12-01 to 12-05 | Host reset ([INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md)); `VaultSealed` paged throughout | About 3 days 20 h |

The lab's resources:

- **Memory for one Vault and no more** (owner, 2026-12-06). On that day the
  host had 4.5 GiB available with 9 GiB of swap in use
  ([capacity model](../architecture/capacity-model.md)).
- **One host,** so extra Vault nodes would share its disk and power and
  survive nothing more.
- **One operator.**
- **No cloud account** for an auto-unseal key (owner, 2026-11-30).

## Decision

**Vault stays a single node with Shamir unseal. Its single point of failure
is accepted** as part of the lab's design, because resources are limited
and this is a lab. In this respect the platform is **not production
ready**, and the records say so rather than imply otherwise.

There will be no extra Vault nodes, on the host or anywhere else, under
this decision.

**Vault is backed up automatically** (owner, 2026-12-06), so the single
node risks downtime but not data. Today every backup is taken by hand; the
three that exist (2026-11-27, 11-29 and 12-05) were six days apart at
most, and the DR plan's gap T4 is that a backup can be older than the last
Vault change. The design is below;
[CHG-2026-12-06-vault-automatic-backups](../changes/CHG-2026-12-06-vault-automatic-backups.md)
builds it.

## What keeps the accepted risk bounded

All of these exist today:

| Control | What it does | Evidence |
|---|---|---|
| `VaultSealed` and `VaultUnavailable` (page) | Say within minutes that Vault is sealed or down | `monitoring/prometheus/rules/vault.yml`; paged through 12-01 to 12-05 |
| External dead man's switch | Says when the host or its alerting is down, which `VaultSealed` can't | [CHG-2026-12-05-dead-mans-switch](../changes/CHG-2026-12-05-dead-mans-switch.md) |
| Encrypted snapshot on a USB disk | Data survives the loss of the host | [Restore drill](../runbooks/vault-restore-drill.md#results) |
| Restore drill | Restore is rehearsed: 6/6 checks in 115 s on 2026-12-05 | The same |
| Full-platform DR | Vault back in 60 min from nothing, operator present | [DR results](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29) |

**The cost today is nil:** no workload reads Vault at runtime yet; only the
smoke test does.

## Automatic backups

What they protect against, and what not:

| Risk | Covered |
|---|---|
| Vault's data lost: host disk failure, corruption, a bad change or a deleted secret | **Yes**, to the last backup |
| A backup older than the last change (DR gap T4) | **Yes**, within one interval |
| Vault sealed after a restart (downtime) | **No.** That is the accepted single point of failure |
| Fire or theft taking the host and the USB disk together | **No.** An off-site copy is DR gap T12, still open |

Design:

- **Schedule:** every 6 hours, by a systemd timer with `Persistent=true`, as
  the etcd backup does. A run missed while the host was suspended runs on
  resume. The operator also runs it by hand after any Vault change.
- **Identity:** an AppRole `vault-backup` whose policy allows only `read` on
  `sys/storage/raft/snapshot` (`vault/policies/vault-backup.hcl`). Its
  tokens last 5 minutes, and its secret ID works only from the host's own
  addresses. The secret ID lives in one file on the host, mode `0600`.
  - **If it is stolen,** it can only take a snapshot. A snapshot is
    encrypted by Vault itself and opens only with 3 of the 5 unseal shares,
    which are never on the host.
  - The AppRole and policy are Vault-side configuration, so the operator
    applies them (ADR-007).
- **Encryption:** each snapshot is also encrypted with `gpg` to a dedicated
  backup **public** key. The private key lives only in KeePassXC, so the
  host can write backups but not read them. A passphrase in a file on the
  host was rejected: it would sit beside the backups it protects.
- **Where:** the encrypted file and its SHA-256 go to a local spool, then to
  the USB disk (`kif-vault/auto/`) whenever it is mounted. The USB disk is a
  separate physical device, so a dead host disk doesn't take the backups.
- **Retention:** 30 days of automatic backups, about 120 files of 40 KB. The
  hand-made and drill backups are kept as now.
- **Monitoring,** following the etcd backup lesson
  ([INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)):
  - The job writes when it last ran and when it last succeeded.
  - `VaultBackupStale` (ticket): no success for over 13 hours, with
    30 minutes' grace, so a night's suspend doesn't trip it (the missed run
    happens on wake).
  - `VaultBackupUnknown` (ticket): the job itself hasn't reported, so the
    backup's age can't be known.
  - `VaultBackupNotOnUsb` (ticket): the USB copy is more than 7 days old.
    The fix is to plug the disk in.
  - A sealed Vault makes runs fail. `VaultSealed` already pages for that,
    so no extra page.
- **Proof that a backup restores:** the restore drill uses the newest
  automatic backup. That proves the whole chain: the AppRole, the public-key
  encryption, the USB copy, and the private key from KeePassXC.

The resulting **Vault RPO is 6 hours** of awake time, down from "the last
time the operator remembered".

## Consequences

- **Any Vault restart, crash, host reboot or power cut seals Vault** until
  the operator enters the shares. After a host boot, unsealing is part of
  bringing the platform back.
- **While Vault is sealed:**
  - New logins fail.
  - Running workloads keep the secrets they already have.
- **A host failure is a DR,** proven at 60 minutes for Vault. With
  automatic backups it loses at most 6 hours of Vault changes.
- **The rule for workloads that will use Vault:** a workload that reads
  Vault at runtime, as production-debug will (ADR-007 item 3), must keep
  running when Vault is sealed. It reads its secret at start and caches it,
  rather than calling Vault on every request. Otherwise a Vault outage
  becomes that workload's outage.
- **Assurance:** "Vault high availability" is recorded as **Boundary**.
  "Vault survives a restart without a human" stays **Designed**
  (CHG-2026-11-29, deferred).

## What production would need

For the record only; none of it is planned here:

- Vault on several servers in separate failure domains.
- Auto-unseal from an external key service, so restarts need no human.
- Backups held off-site, in more than one copy (the automatic backups above
  stay on site).
- Recovery shares held in more than one place.

## Revisit when

- A workload depends on Vault at runtime and its outage would cost
  something real.
- The host gains memory, or a second machine is available.
- A cloud account becomes acceptable (CHG-2026-11-29 resumes).
