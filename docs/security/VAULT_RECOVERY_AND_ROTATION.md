# Vault recovery and rotation

Vault is an independent security control plane and must have recovery
procedures that do not depend on Kubernetes availability.

## Current recovery facts

- Integrated Raft storage: `/opt/vault/data`.
- Current deployment: single node, `kif-vault-01`.
- Shamir configuration: five shares, threshold three.
- Initial snapshot: `~/vault-backups/kif-vault-initial.snap`.
- Recovery material: KeePassXC under `KIF Infrastructure/Vault`.

The initial snapshot resides on the same host as Vault. An independent,
encrypted backup is kept on removable media and was restored successfully in
the 2026-11-27 drill ([results](../runbooks/vault-restore-drill.md#results)).
Since 2026-12-07, backups are also taken automatically every 6 hours,
encrypted to a backup public key whose private key is only in KeePassXC, and
copied to the same USB disk
([runbook](../runbooks/vault-automatic-backups.md),
[CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md)).

## Rotation principles

- Revoke compromised or obsolete Vault tokens promptly.
- Rotate workload credentials by changing the source secret and allowing
  workloads to obtain a new short-lived Vault token.
- Rotate AppRole SecretIDs only for external automation that actually uses
  AppRole. Today that is the automatic backup (`vault-backup`, snapshot read
  only); its SecretID does not expire and is rotated if it may have leaked
  ([CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md), step 2).
- Never place recovery shares, root tokens, SecretIDs, or secret values in Git,
  Kubernetes manifests, chat, or incident bundles.
- Preserve audit evidence for administrative rotations.

## Backup and restore drill

Snapshot export, encrypted storage on removable media, restore into an
isolated Vault instance, unseal with production shares and post-restore
verification are scripted and timed in the
[Vault backup and restore drill](../runbooks/vault-restore-drill.md).

The Vault host itself is rebuildable: role `vault-server`
(`16-vault-server.yml`) installs the pinned package, configuration and
directories, and the TLS material is restored from the encrypted USB
archive. Both were used in the
[2026-11-29 DR](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29), where
Vault was back in 60 minutes. Still deferred: post-restore verification of
audit-log contents.
