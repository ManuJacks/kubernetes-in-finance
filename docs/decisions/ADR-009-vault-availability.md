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

## Consequences

- **Any Vault restart, crash, host reboot or power cut seals Vault** until
  the operator enters the shares. After a host boot, unsealing is part of
  bringing the platform back.
- **While Vault is sealed:**
  - New logins fail.
  - Running workloads keep the secrets they already have.
- **A host failure is a DR,** proven at 60 minutes for Vault.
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
- Backups held off-site, in more than one copy.
- Recovery shares held in more than one place.

## Revisit when

- A workload depends on Vault at runtime and its outage would cost
  something real.
- The host gains memory, or a second machine is available.
- A cloud account becomes acceptable (CHG-2026-11-29 resumes).
