# CHG-2026-11-29: Vault auto-unseal and an external dead man's switch

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-007](../decisions/ADR-007-external-vault-secrets-management.md) (external Vault); [DR plan](../dr/DR-PLAN-full-platform.md) section 9 (2026-11-29 DR: Vault needed the operator to unseal); [Vault recovery and rotation](../security/VAULT_RECOVERY_AND_ROTATION.md); `monitoring/prometheus/rules/alerting-pipeline.yml` ("Prometheus failing entirely ... needs an external dead man's switch"); [ADR-009](../decisions/ADR-009-vault-availability.md) (Vault availability: one node, single point of failure accepted, 2026-12-06) |
| Configuration items | `/etc/vault.d/vault.hcl` (new `seal` stanza); Vault seal type and recovery keys; seal credentials under `/etc/vault.d/`; a KMS key and IAM objects in the chosen cloud; `monitoring/prometheus/rules/`, `monitoring/alertmanager/alertmanager.yml`; `scripts/dr/50-restore-vault.sh`, `scripts/drills/vault-restore-drill.sh` |
| Implemented by | Terraform (new root module for the cloud key); Ansible `16-vault-server.yml`, role `vault-server` (new `vault_seal` variable); `13-monitoring.yml` |
| Risk | **High until rehearsed, then Moderate.** The migration restarts Vault, which seals it, and rewrites how its root key is protected. After it, every Vault snapshot can only be decrypted using the cloud key: losing the key or the cloud account loses all Vault data. Mitigated by a fresh USB snapshot first, a full rehearsal on a throwaway Vault, a tested migrate-back, deletion protection and alerts on the key |
| Change window | Operator present with 3 of 5 unseal shares and sudo; about 1 h; nothing else changing on the host |
| Pull request | Not yet |
| Status | **Deferred 2026-11-30.** Planning only, not approved. Auto-unseal needs a key in an external cloud KMS, and the platform owner has chosen not to take on a cloud account for now. See [Deferral](#deferral) |

## Justification

Vault is single-node and Shamir-sealed. Any restart, crash, host reboot or
power cut leaves it sealed until a person types 3 shares:

- 2026-11-27: after a host boot, Vault was sealed for about 4 hours before
  anyone noticed. Every Vault-backed workload login failed for that time.
- 2026-11-29 DR: the platform recovered in 60 minutes, but Vault could only
  come back with the operator present.

The host monitoring alerts on a sealed Vault (`VaultSealed`), but nothing
alerts when the host or the monitoring itself is down: the
alerting-pipeline rules say so themselves.

This change closes item 13 of the staff-skills rubric ("the secrets service
survives failures"): Vault returns unsealed without a human after a restart,
crash or reboot, and a dead or partitioned host is reported by something
that does not run on that host.

## Scope

In scope:

1. Auto-unseal through a cloud KMS key (Vault community edition seals:
   `ocikms`, `awskms`, `gcpckms`, `azurekeyvault`; `pkcs11` is
   Enterprise-only).
2. Migration of the existing Vault from Shamir to that seal. The 5 Shamir
   shares become recovery keys (still 3 of 5).
3. An external dead man's switch for the monitoring path.
4. DR and drill scripts updated for the new seal.

Not in scope: surviving the loss of the whole host. That needs three Raft
nodes on separate machines and is a separate change (see "Later").
Losing the host remains a DR, proven at 60 minutes on 2026-11-29.

## Design (proposed; final choice under Next steps)

### Seal

| | OCI (proposed) | AWS (alternative) |
|---|---|---|
| Vault stanza | `seal "ocikms"`: `key_id`, `crypto_endpoint`, `management_endpoint`, `auth_type_api_key = "true"` | `seal "awskms"`: `region`, `kms_key_id` |
| Host credential | OCI API signing key (RSA key pair) of a dedicated user: a static, asymmetric credential | IAM Roles Anywhere with a client certificate from the KIF Internal Root CA: short-lived sessions, nothing static |
| Least privilege | Compartment `kif-vault`, group `vault-seal`, a policy allowing only *use* of the one key | A role limited to `kms:Encrypt`, `kms:Decrypt`, `kms:DescribeKey` on the one key; trust limited to the certificate `vault-seal.kif.io` |
| Tamper alerts | OCI Events + Notifications (email) on the key being disabled, scheduled for deletion, or its policy changed | EventBridge + SNS on `DisableKey`, `ScheduleKeyDeletion`, `PutKeyPolicy` |
| Usage record | OCI Audit (on by default) | CloudTrail event history |
| Cost | $0 within Always Free (to confirm at sign-up) | About $1/month |

Common to both:

- **The key:** symmetric, the longest deletion waiting period allowed, and rotation enabled.
- **As code:** the key and IAM objects are defined in Terraform, in a separate root module (`terraform/vault-seal/`) with its own state.
- **Credential files:** owned by `vault`, mode `0600`, and included in the host key archive on the USB disk (`kif-host-pki-*.tar.gpg`).
- **Template:** `vault.hcl.j2` gets the `seal` block only when `vault_seal != "shamir"`. The default stays `shamir`, so the file renders byte-identically until the switch, and the role cannot restart (seal) Vault by accident.

### Dead man's switch

- **The heartbeat:** a `Watchdog` rule (`vector(1)`, always firing) is routed by Alertmanager to a healthchecks.io webhook every 5 minutes. The URL is read from `/etc/alertmanager/secrets/`, like the ntfy URLs, and is never committed.
- **Missed heartbeat:** healthchecks.io notifies out of band when the heartbeat stops. That happens if the host is down, Prometheus or Alertmanager is dead, or the network is partitioned.
- **Tests:** `promtool` rule tests and `amtool` route tests, beside the existing ones.

## Preconditions (before the change window)

1. Every Next steps decision made; ADR-009 written and merged.
2. Cloud account ready, with the account owner's MFA and recovery codes in
   KeePassXC.
3. Terraform for the seal applied; tamper alerts tested (a test event
   reaches the operator's email).
4. Rehearsal passed (Implementation step 1), including the migrate-back.
5. Dead man's switch live and tested (E4 below), so a failed change is
   noticed even if monitoring breaks.
6. A Vault snapshot taken that day, encrypted to the USB disk with its
   `.sha256`, and the DR preflight's Vault checks passing.
7. Vault unsealed and healthy; `scripts/vault-kubernetes-smoke-test.sh`
   passes.

## Implementation

1. **Rehearse** (new `scripts/drills/vault-seal-migration-drill.sh`, no impact on the live Vault):
   1. Restore a copy of the newest snapshot into a throwaway Vault, the same way the restore drill does.
   2. Add the seal stanza, restart, and run `vault operator unseal -migrate` with the throwaway's shares.
   3. Restart again and confirm it unseals with no input.
   4. Block the seal endpoint, restart, confirm it stays sealed, then unblock and record whether it unseals *by itself* or needs a restart.
   5. Migrate back to Shamir (`disabled = "true"` on the seal stanza, then `unseal -migrate` with the recovery keys).
   6. Time each step.
2. **Snapshot:** take a fresh encrypted snapshot to the USB disk, as on 2026-11-29 at 19:39Z.
3. **Apply** `16-vault-server.yml -e vault_seal=<type>`. Vault restarts sealed.
4. **Migrate:** run `vault operator unseal -migrate` 3 times with the real shares.
5. **Check** `vault status`: the seal type is the new one, the recovery seal type is `shamir`, and the recovery shares are 5 with a threshold of 3.
6. **Snapshot again**, now under the new seal, to the USB disk.
7. **Verify** with E1–E6 below and capture redacted evidence in `docs/security/evidence/`.
8. **Update** the following, with the Vault restore phase rehearsed again:
   - `scripts/dr/50-restore-vault.sh`: initialise with recovery keys, restore with `-force`, and let the seal unseal it
   - the restore drill
   - DR plan phase 4
   - `VAULT_RECOVERY_AND_ROTATION.md`
   - the preflight

## Test plan and evidence

| # | Test | Pass when |
|---|---|---|
| E1 | `sudo systemctl restart vault` | Unsealed in under 30 s with no input; smoke test returns 200 / 403 |
| E2 | Reboot the host | Unsealed after boot with no input; smoke test passes |
| E3 | Block the KMS endpoint, then restart Vault | Stays sealed; `VaultSealed` notifies; after unblocking it recovers as the rehearsal recorded (by itself, or by one restart, with no shares) |
| E4 | Stop Prometheus (and, separately, Alertmanager) | healthchecks.io notifies within 15 minutes; clears after restart |
| E5 | Restore drill with the new seal | All checks pass |
| E6 | Recovery keys are valid | A root token generated with 3 recovery keys, then revoked immediately; both recorded in the Vault audit log |

Before applying: the template renders byte-identically with
`vault_seal=shamir` (a test), `ansible-lint` and `--check` show no change on
the live host, and the new rules and routes pass `promtool` and `amtool`.

## Backout plan

Set `disabled = "true"` on the seal stanza, keeping its settings so Vault can
still reach the key. Restart, then run `vault operator unseal -migrate` with
3 recovery keys. Vault is back to Shamir with the original shares. This is
proven in the rehearsal (step 1) before the real change.

If the migration itself fails partway: stop Vault and restore the
pre-change snapshot (step 2) into a Shamir Vault with
`scripts/dr/50-restore-vault.sh`, which was proven in the 2026-11-29 DR.

Trigger: Vault not unsealed and passing the smoke test within 15 minutes of
step 3.

## Risks and trade-offs to accept

- **Key or account loss means Vault data loss.** After the migration, Vault's
  root key and every snapshot can only be unwrapped with the cloud key.
  - Mitigations:
    - the deletion waiting period
    - tamper alerts
    - account MFA and recovery codes in KeePassXC
    - for OCI, upgrading to Pay-As-You-Go, which keeps Always Free resources free and is reported to protect free-only accounts from reclamation, with a $1 budget alert
    - a written re-seed list of the KV secrets
  - Old Shamir snapshots are kept on the USB disk as a fallback for data up to the change.
- **A static credential on the host (OCI only).** Mitigations:
  - it can only use the one key
  - rotation every 90 days, with an alert on its age
  - its fingerprint is checked in the Audit log
- **A new external dependency at start-up.** A running Vault does not need
  the KMS, but a starting one does. Without the network, Vault stays sealed
  and `VaultSealed` notifies, which is the same as today's behaviour.
- **Root-level operations still need people.** Generating a root token or
  rekeying needs 3 recovery keys. That is intended.

## Deferral

**Decision (2026-11-30, platform owner):** not now. Auto-unseal needs the
root key protected by something off the host, which here means a cloud KMS
account. The owner does not want to take on a cloud account and its cost
for now. The plan above stays as written, so the work can resume without
being designed again.

**What stays true while deferred:**

- Any Vault restart, crash, host reboot or power cut seals Vault until a
  person enters 3 of 5 shares. Workloads that log in to Vault fail until
  then; running workloads keep the secrets they already have.
- `VaultSealed` notifies through ntfy as soon as Prometheus sees it, which
  is what shortened the 2026-11-27 four-hour outage. It does not help if the
  whole host is down.
- Recovery is the existing runbook ([Vault recovery and
  rotation](../security/VAULT_RECOVERY_AND_ROTATION.md)); the DR plan
  already assumes the operator is present to unseal.
- Staff-skills rubric item 13 stays partial.

**Considered and rejected as substitutes:**

- *Transit auto-unseal from a second Vault on the same host:* the second
  Vault is itself sealed after a reboot, so it moves the problem rather than
  solving it.
- *Keeping the unseal shares on the host* (for example a boot-time script):
  anyone who reads the host's disk could then open Vault. That removes the
  protection that sealing exists for.

**The dead man's switch does not need a cloud KMS.** Its part of this plan
(the `Watchdog` route to a heartbeat service) can be split into its own
change if a free heartbeat service is acceptable; it is deferred with the
rest until someone decides that.

**Resume when** a cloud account is acceptable (the OCI Always Free or AWS
options below), or the platform gets a second machine that can hold the
seal key. Re-read the Next steps then: free-tier terms and prices may have
changed.

## Next steps (deferred; for when the work resumes)

1. **Cloud provider:** OCI Always Free (proposed: $0 and the native `ocikms`
   seal, but a static API key) or AWS (about $1/month, Roles Anywhere with no
   static key). GCP or Azure would also work.
2. **Account set-up and region:** the account owner creates the account and
   chooses the home region, which is permanent and holds the key. For OCI,
   decide on upgrading to Pay-As-You-Go.
3. **Accept the key-loss trade-off,** and decide how long the pre-change
   Shamir snapshots are kept on the USB disk.
4. **Key protection:** HSM-protected or software-protected key (check the
   free-tier limits at sign-up), and the deletion waiting period.
5. **Dead man's switch:** create the healthchecks.io account, and choose
   where it notifies (email, phone app, ntfy) and the grace period.
6. **Credential rotation interval:** proposed 90 days.
7. **Change window:** date and time, with the operator, the shares and about 1 hour.
8. **Then:** write and merge ADR-009, build the Terraform, the role change,
   the drill and the monitoring rules on a branch with CI, and run the
   rehearsal.

## Later (separate change)

Three-node Raft so Vault survives the loss of the host: for example, two
Always Free ARM VMs joined to the host over WireGuard or Tailscale. It needs
its own design for networking, cross-site latency and holding secrets in the
cloud.

## Post-implementation review

| Question | Answer |
|---|---|
| Implemented as planned? | |
| Success check met? | |
| Unplanned impact? | |
| Lesson | |
