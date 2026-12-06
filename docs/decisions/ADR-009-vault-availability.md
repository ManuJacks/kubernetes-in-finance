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
what **one operator** would build to run this platform for real. And it sets
the **lab path**: which parts of that design this lab can show, and how,
without pretending one host is several failure domains.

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

## Operated by one person

The platform has one operator, in production as in the lab. That shapes
the design more than any technology choice:

- **The operator sleeps, travels and gets ill.** Any failure that can
  happen at night either recovers with no human, or waits safely, with no
  data lost, until the operator is back.
- **A page is only for what only a human can fix.** Everything automation
  can handle, it handles.
- **Nothing needs two people.** Separation of duties is impossible, so
  sensitive actions are made **visible** instead (detective controls).
- **Routine work stays under about an hour a month,** or it won't get done.
- **The operator being unavailable is a failure mode,** with a plan.

## Requirements (production)

| # | Requirement | Measure |
|---|---|---|
| R1 | Logins and reads more available than any dependent service | SLO: **99.9%** of one-minute synthetic logins succeed, monthly (about 43 min of budget). Tighter than the API's 99%. Higher would promise more than one operator can deliver when a failure needs a human |
| R2 | A restart, crash or reboot of a node needs no human | Auto-unseal. A restarted node rejoins unsealed in under 1 min |
| R3 | Losing one node or one zone loses no data and needs no human | Raft quorum survives; a new leader within seconds (measured, R3 target under 10 s) |
| R4 | Losing a region or site is recoverable | Restore from snapshot elsewhere: **RPO 1 h**. RTO **1 h once the operator starts, within 12 h** of the loss (the operator may be asleep) |
| R5 | The key that unseals Vault is never on a Vault node, and its loss is guarded | External KMS key with deletion protection and tamper alerts |
| R6 | Recovery keys can't be lost or stolen from one place, and their use is visible | 3 of 5 shares, spread so that no one place holds three. Every root token, rekey or seal change alerts |
| R7 | Running workloads ride through a short Vault outage | A pod that already has its secret keeps working for at least 1 h without Vault |
| R8 | Every failure is detected by something outside its failure domain | Probes and the dead man's switch run elsewhere |
| R9 | Vault runs unattended while the operator is away, and someone else can recover it | Two weeks without the operator: no expiry or full disk in that time. A break-glass runbook for one trusted person |

## Decision: production reference design

This is for one operator running the platform on real infrastructure. **None of
it runs on the lab host**, which keeps one Vault (see Lab path).

### 1. Three Raft voters across three zones

Integrated storage (Raft), the same as today, with **three voting nodes, one
in each of three availability zones**. Quorum is two:

- Losing any one node or zone leaves two, so writes continue with no human
  (R3).
- While one node is being patched, a second failure stops writes. That is
  accepted: patching is scripted, takes minutes, and starts only when all
  three are healthy.
- Five nodes (HashiCorp's reference) would keep a margin during patching,
  but means more to patch, watch and pay for. That suits a team, not one
  operator.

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
- **Recovery keys:** the Shamir shares become recovery keys, 3 of 5 (R6).
  They don't unseal; they authorise root operations: generating a root
  token, rekeying, and migrating the seal. One operator holds them all, so
  they are spread **2-2-1 across three places**, for example the password
  manager (2), an offline copy at home (2), and a sealed break-glass
  envelope with a trusted person (1):
  - No one place holds three, so stealing one place doesn't open Vault.
  - The operator needs two places, so losing any one doesn't lock them out.
  - The trusted person can recover with their envelope plus the offline
    copy, by the break-glass runbook (R9).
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

- **Hourly, automatic:** a scheduled job on a node runs `vault operator raft
  snapshot save` and writes the snapshot to object storage in **another
  region**, with object lock (immutable for 30 days) (R4). It runs whether
  or not the operator is there.
- **Monitored:** an alert fires when the newest snapshot is older than
  90 minutes, as `EtcdBackupRPOAtRisk` does for etcd. A separate alert
  fires when its age can't be measured (the lesson of
  [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)).
- **Drilled:** a quarterly restore into the DR region, scripted so one
  person runs it in minutes, with measured RTO, as the restore drill does
  today (115 s).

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
- **Root actions are visible (R6):** the audit log is shipped off the
  nodes, and a root token, a rekey, a seal change or a policy change sends
  a notification. With one operator, these should only ever be the
  operator's own actions; anything else is an incident.
- **What pages:** only what needs a human now: quorum lost, the login SLO
  burning fast, snapshots stale or unknown, the KMS key tampered with. A
  single node down or sealed is a ticket, because the other two serve.

### 7. Operations

- **Patching:** monthly, scripted, one node at a time, only when all three
  are healthy; `vault operator step-down` before restarting the leader.
- **Recovery-key check:** yearly, the operator proves each place's shares
  still work, generating a root token and revoking it at once, both in the
  audit log (as E6 of CHG-2026-11-29). The trusted person's envelope is
  checked to be sealed, not opened.
- **Before time away:** certificates valid for longer than the absence,
  disk headroom checked, snapshot alerts green. Then nothing should need
  the operator (R9).
- **Break-glass runbook:** written for someone who doesn't run Vault
  daily: how to reach the offline copy, restore from a snapshot, and
  confirm logins work.
- **Seal-key loss:** a written procedure. Loss of the KMS key with no
  replica is **total loss of Vault data**; the mitigations are the waiting
  period, tamper alerts and the DR-region replica.

## Failure modes

| Event | Lab today | Production design | Detected by |
|---|---|---|---|
| Vault process restarts | Sealed until a human enters 3 shares | Unseals itself (R2) | `VaultSealed` if it doesn't |
| Host or node reboots | Sealed; the 12-01 reset meant 3 days 20 h | That node rejoins unsealed; the others serve | Peer count |
| One node or zone lost | Not applicable: one host | Quorum holds (2 of 3 left); a new leader; no human | Peer count, leader change (ticket) |
| A second node lost, or one during patching | Not applicable | No quorum: reads and writes stop. The operator restores or rebuilds when awake (R4) | Login SLI, external probe (page) |
| Region lost | Not applicable | Restore in the DR region, within 12 h of the loss (R4) | External probe, dead man's switch |
| KMS unreachable | Not applicable | Running nodes carry on; a restarting node stays sealed until it can reach the key | Seal errors, `VaultSealed` |
| KMS key disabled or deleted | Not applicable | Tamper alert at once; deletion waits out the waiting period | KMS audit, tamper alert |
| Bad write or deleted secret | Restore the newest USB snapshot | Restore an hourly snapshot (RPO 1 h) | People, audit log |
| Certificate expiry | `VaultCertificateExpiringSoon` | The same | The same |
| Kubernetes API down | Logins fail; running pods unaffected | The same; Vault Agent caches carry pods through | Login SLI |
| Whole host lost (lab) | DR from USB, 60 min, operator present | Not applicable | Dead man's switch |
| Operator asleep | Vault stays sealed until morning after any restart | Node and zone failures recover by themselves; anything else waits safely | — |
| Operator away or ill for days | Vault sealed until they return | Runs unattended (R9); the trusted person can restore by the break-glass runbook | Their notifications |
| A root token is created by someone else | Not detected | Notification from the audit log; treated as an incident | Audit log alert |

## Options considered (production)

| Option | Verdict |
|---|---|
| One node with auto-unseal | Fixes restarts (R2), not node loss (R3). A step, not the target |
| Five Raft nodes over three zones | Keeps a margin during patching, but more to patch, watch and pay for. The choice for a team, not one operator |
| A managed secrets service (managed Vault, or the cloud's secrets manager) | **The lowest-toil option for one operator:** the provider runs HA, patching and backups. Not the reference here because ADR-007 runs Vault itself, but a real one-person team should weigh it first. It needs a cloud account and ties secrets to the provider |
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
| 0b | **Recovery shares spread 2-2-1** and a **break-glass runbook** (R6, R9): today all five shares are in KeePassXC (ADR-007), one place | Recovery by someone else; no single place opens Vault | Proposed: owner action, needs no memory, cloud or build. Only the runbook is written here |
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

1. **Accept the production reference design** (R1 to R9, sections 1 to 7)
   as the target that changes are measured against.
2. **Approve Stage 1,** the HA and seal drill: repository and CI only, no
   host memory, off the API path (error budget freeze exception 3).
3. **Stage 2:** keep it deferred until a cloud account is acceptable
   (unchanged), or reopen that decision.
4. **Stage 0b:** where the three share places are, and who the trusted
   person is, if anyone. Without one, R9's break-glass is not met, and the
   record says so.

## Consequences

- The lab's secrets availability does not change until Stage 2. The
  assurance row "Vault survives a restart without a human" stays
  **Designed**.
- Stage 1 would make the HA and seal *procedures* tested and timed, so the
  operator starts from rehearsed runbooks, not documents.
- Stage 0b is the only stage that improves the live lab now: it removes the
  single place that holds every share.
- The 99.9% target in R1 is a production number. The lab has no login
  SLI; adding one is Stage 4.
