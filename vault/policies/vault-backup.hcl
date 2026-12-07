# Automatic Vault backups (ADR-009, CHG-2026-12-06-vault-automatic-backups):
# take a Raft snapshot, nothing else. A snapshot is encrypted by Vault's own
# barrier and opens only with 3 of the 5 unseal shares.
path "sys/storage/raft/snapshot" {
  capabilities = ["read"]
}
