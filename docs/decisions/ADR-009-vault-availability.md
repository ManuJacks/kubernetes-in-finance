# ADR-009: Vault availability: high availability and auto-unseal

- **Status:** **Proposed** 2026-12-06. Prepared by Claude for the platform
  owner; not accepted. Nothing is built or changed.
- **Scope:** the secrets service of
  [ADR-007](ADR-007-external-vault-secrets-management.md): how it stays
  available, in production and in this lab
- **Related:** [CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md)
  (auto-unseal migration plan, deferred), the
  [Vault restore drill](../runbooks/vault-restore-drill.md), the
  [DR plan](../dr/DR-PLAN-full-platform.md)

This record does two things. It sets the **production reference design**:
what a team would build to run this platform for real. And it sets the
**lab path**: which parts of that design this lab can show, and how, without
pretending one host is several failure domains.

## Context

Vault is one node with Shamir unseal, on the same host as every cluster VM
(ADR-007). Every restart leaves it sealed until a person enters 3 of 5
shares:

| When | What happened | Sealed for |
|---|---|---|
| 2026-11-27 | Host boot; nobody noticed (no alert yet) | About 4 h |
| 2026-11-29 | Full DR; Vault back only with the operator present | Part of the 60 min Vault RTO |
| 2026-12-01 to 12-05 | Host reset ([INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md)); `VaultSealed` paged throughout | About 3 days 20 h |

No workload reads Vault at runtime yet (only the smoke test does), so these
outages cost nothing. That changes when production-debug reads its secret
from Vault (ADR-007, outstanding item 3). A production readiness review of
the design (2026-12-05) scored secrets availability lowest, with data
durability and paging: 3 out of 10.

Vault is a **tier 0 dependency**. Every Vault-backed workload adds Vault's
unavailability to its own, so Vault must be more available than anything
that depends on it.

## Requirements (production)

| # | Requirement | Measure |
|---|---|---|
| R1 | Logins and reads more available than any dependent service | SLO: **99.95%** of one-minute synthetic logins succeed, monthly (about 22 min of budget). Tighter than the API's 99% |
| R2 | A restart, crash or reboot of a node needs no human | Auto-unseal. A restarted node rejoins unsealed in under 1 min |
| R3 | Losing one node or one zone loses no data and needs no human | Raft quorum survives; a new leader within seconds (measured, R3 target under 10 s) |
| R4 | Losing a region or site is recoverable | Restore from snapshot elsewhere: **RPO 1 h, RTO 1 h** |
| R5 | The key that unseals Vault is never on a Vault node, and its loss is guarded | External KMS key with deletion protection and tamper alerts |
| R6 | No single person can recover Vault or create a root token | Recovery keys split 3 of 5 across five named people |
| R7 | Running workloads ride through a short Vault outage | A pod that already has its secret keeps working for at least 1 h without Vault |
| R8 | Every failure is detected by something outside its failure domain | Probes and the dead man's switch run elsewhere |

## Decision: production reference design

This is for a team running the platform on real infrastructure. **None of
it runs on the lab host**, which keeps one Vault (see Lab path).

### 1. Five Raft voters across three zones

Integrated storage (Raft), the same as today, with **five voting nodes
spread 2-2-1 over three availability zones**, as in HashiCorp's integrated
storage reference architecture. Quorum is three:

- Losing any one zone leaves at least three nodes, so writes continue (R3).
- With one node down for patching, the cluster still survives one more node
  failure. With three nodes it would not.

Nodes are dedicated VMs, **not pods in the cluster they serve**. ADR-007's
principle stands: Kubernetes must not hold the secrets needed to recover
Kubernetes.

### 2. Auto-unseal with a cloud KMS key

Each node's `seal` stanza points at one KMS key (`awskms`, `gcpckms`,
`azurekeyvault` or `ocikms`; all in Vault community edition):

- **The key:** in the same region as the cluster, with the longest deletion
  waiting period, rotation on, and alerts on disable, delete or policy
  change (R5). A replica of the key in the DR region, because snapshots are
  encrypted under the seal: **without the key, the snapshots are unreadable**.
- **Node identity:** each node reaches the key with the cloud's workload
  identity (an instance role), so there's no static credential on disk.
- **Recovery keys:** the Shamir shares become recovery keys, 3 of 5, held
  by five people (R6). They don't unseal. They authorise root operations:
  generating a root token, rekeying, and migrating the seal.
- **For a regulated firm:** check the KMS's current FIPS 140 validation
  level against the firm's requirement. An HSM through PKCS#11 needs Vault
  Enterprise.

### 3. One address, health-checked

A load balancer in front of all nodes, health-checked on
`/v1/sys/health?standbyok=true`: unsealed active nodes and standbys pass,
sealed nodes (503) are removed. In community edition a standby forwards
requests to the active node, so a client never needs to know which node
leads. Autopilot (in community edition) removes dead servers and waits for
a new node to stabilise before it votes.

### 4. Backups that survive the region

Community edition has no automated snapshots. Instead:

- **Hourly:** a scheduled job on a node runs `vault operator raft snapshot
  save` and writes the snapshot to object storage in **another region**,
  with object lock (immutable for 30 days) (R4).
- **Monitored:** an alert fires when the newest snapshot is older than
  90 minutes, as `EtcdBackupRPOAtRisk` does for etcd. A separate alert
  fires when its age can't be measured (the lesson of
  [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)).
- **Drilled:** a quarterly restore into the DR region, with measured RTO,
  as the restore drill does today.

### 5. Workloads tolerate Vault being down (R7)

Running workloads should not depend on Vault every minute:

- **Vault Agent caches:** each workload reads secrets through Vault Agent
  (sidecar or init plus sidecar), which caches and renews them. A pod that
  has its secret keeps it while Vault is away.
- **TTLs sized for outages:** token and lease TTLs are at least as long as
  the outage the workload must ride through. Today's role is `ttl=15m`,
  `max_ttl=1h`, which covers a 1-hour outage only if the secret itself
  outlives the token. Static KV secrets do; dynamic ones need their lease
  sized.
- **Blast radius:** during a Vault outage, only new pods and new logins
  fail. That is what the SLO in R1 counts.

The dependency also runs the other way. Kubernetes logins need Vault to
call the cluster's TokenReview API, so a Kubernetes API outage stops
Vault logins even when Vault is healthy. The login SLI counts that too,
which is correct: it is what a workload sees.

### 6. Monitoring

On top of today's `VaultSealed`, `VaultUnavailable`, `VaultProbeAbsent` and
`VaultCertificateExpiringSoon`:

- **Per node:** sealed state, and Raft peer count against expected.
- **Leadership:** leader changes per hour; a flapping leader is a ticket.
- **Autopilot health**, and the seal's errors talking to the KMS (a node
  that can't reach the key won't unseal on its next restart).
- **Snapshot age** (from section 4).
- **Login SLI:** a synthetic Kubernetes-auth login every minute, from inside
  the cluster, feeding the R1 SLO with burn-rate alerts (ADR-006).
- **From outside:** one probe from outside the platform's failure domain,
  next to the dead man's switch (R8).

### 7. Operations

- **Patching:** one node at a time; `vault operator step-down` before
  restarting the leader.
- **Recovery-key ceremony:** yearly, each holder proves their key, with a
  root token generated and revoked at once, both in the audit log (as
  E6 of CHG-2026-11-29).
- **Seal-key loss:** a written procedure. Loss of the KMS key with no
  replica is **total loss of Vault data**; the mitigations are the waiting
  period, tamper alerts and the DR-region replica.

## Failure modes

| Event | Lab today | Production design | Detected by |
|---|---|---|---|
| Vault process restarts | Sealed until a human enters 3 shares | Unseals itself (R2) | `VaultSealed` if it doesn't |
| Host or node reboots | Sealed; the 12-01 reset meant 3 days 20 h | That node rejoins unsealed; the others serve | Peer count |
| One zone lost | Not applicable: one host | Quorum holds (3 of 5 left); a new leader | Peer count, leader change |
| Two zones lost | Not applicable | No quorum: reads and writes stop. Restore in the DR region (R4) | Login SLI, external probe |
| KMS unreachable | Not applicable | Running nodes carry on; a restarting node stays sealed until it can reach the key | Seal errors, `VaultSealed` |
| KMS key disabled or deleted | Not applicable | Tamper alert at once; deletion waits out the waiting period | KMS audit, tamper alert |
| Bad write or deleted secret | Restore the newest USB snapshot | Restore an hourly snapshot (RPO 1 h) | People, audit log |
| Certificate expiry | `VaultCertificateExpiringSoon` | The same | The same |
| Kubernetes API down | Logins fail; running pods unaffected | The same; Vault Agent caches carry pods through | Login SLI |
| Whole host lost (lab) | DR from USB, 60 min, operator present | Not applicable | Dead man's switch |

## Options considered (production)

| Option | Verdict |
|---|---|
| One node with auto-unseal | Fixes restarts (R2), not node loss (R3). A step, not the target |
| Three Raft nodes over three zones | Meets R3, but patching a node leaves no margin. Acceptable for a small team; five is the reference |
| Vault in Kubernetes (Helm) | Rejected: Kubernetes would hold the secrets needed to recover Kubernetes (ADR-007) |
| Transit auto-unseal from another Vault cluster | Valid when that cluster is itself HA and auto-unsealed. It moves the root of trust rather than removing it; a cloud KMS is simpler |
| HSM through PKCS#11 | Needs Vault Enterprise. Choose it if the firm's rules require an HSM the firm controls |
| Unseal shares on the host for a boot script | Rejected: anyone who reads the disk could open Vault |

## Lab path

The lab's limits:

- **One host:** every "zone" would be the same disk and power supply
  ([PRB-2026-11-22](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)).
- **No cloud account:** the owner chose not to take one on (CHG-2026-11-29,
  2026-11-30).
- **Memory:** the host has room for **one Vault and no more** (owner,
  2026-12-06). Host services get about 0.9 GiB in total
  ([capacity model](../architecture/capacity-model.md)); on 2026-12-06 the
  host had 4.5 GiB available with 9 GiB of swap in use.
- **The error budget freeze.**

So the live lab keeps **one Vault**. The mechanisms are shown in a drill
that runs on GitHub's runners, not on the host, and the lab states plainly
that it does not show the **failure domains**:

| Stage | What | Shows | Status |
|---|---|---|---|
| 0 | One node, Shamir, `VaultSealed` page, restore drill (115 s), dead man's switch | Detection and recovery | **Now** |
| 1 | **HA and seal drill in CI**, `scripts/drills/vault-ha-drill.sh` (proposed), run by a GitHub Actions job: five throwaway Vault containers on an isolated network, tmpfs only, dummy data. A sixth container gives transit auto-unseal, standing in for the KMS | R2 and R3 mechanics, measured: kill the leader and time the new election, show writes continue; stop three nodes and show writes stop; restart one and show it rejoins unsealed; migrate Shamir to the seal and back with recovery keys; take a snapshot from a standby. **Not** a failure domain | Proposed: the next build |
| 2 | Auto-unseal of the real Vault, by [CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md) | R2 for real | Deferred: needs a cloud account |
| 3 | Raft nodes on other machines (CHG-2026-11-29, "Later") | R3 for real | Out of scope until a second machine |
| 4 | Vault Agent for production-debug when it reads Vault (ADR-007 item 3) | R7 | With that integration |

**Stage 1 in detail:**

- **Runs in CI only, never on the host:** a GitHub Actions job runs it on
  every change to the drill or to Vault's configuration, and weekly. It
  uses no host memory and never touches the live Vault, the cluster or the
  host's configuration. It needs no secrets: every container is created
  and destroyed within the job.
- **Evidence:** each run writes its timings (leader election, rejoin,
  migration) to the job summary. A failing run is detected like any CI
  failure ([CHG-2026-12-05-ci-detection](../changes/CHG-2026-12-05-ci-detection.md)).
- **The same versions as production:** the job uses the live Vault's
  version (2.2.2), pinned by digest, so the drill proves the version that runs.
- **Why transit in the drill:** it's the same `-migrate` procedure and the
  same recovery-key behaviour as a KMS seal, without a cloud account. The
  drill states that the transit Vault sits on the same runner and protects
  nothing.

## Decisions needed from the owner

1. **Accept the production reference design** (R1 to R8, sections 1 to 7)
   as the target that changes are measured against.
2. **Approve Stage 1,** the HA and seal drill: repository and CI only, no
   host memory, off the API path (error budget freeze exception 3).
3. **Stage 2:** keep it deferred until a cloud account is acceptable
   (unchanged), or reopen that decision.

## Consequences

- The lab's secrets availability does not change until Stage 2. The
  assurance row "Vault survives a restart without a human" stays
  **Designed**.
- Stage 1 would make the HA and seal *procedures* tested and timed, so a
  team adopting the design starts from rehearsed runbooks, not documents.
- The 99.95% target in R1 is a production number. The lab has no login
  SLI; adding one is Stage 4.
