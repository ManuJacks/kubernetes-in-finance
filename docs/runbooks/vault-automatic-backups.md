# Runbook: automatic Vault backups

Every 6 hours a user timer, `kif-vault-backup.timer`, saves a Raft snapshot
of Vault, encrypts it to the backup public key, and writes it to the spool
and to the USB disk
([ADR-009](../decisions/ADR-009-vault-availability.md),
[CHG-2026-12-06-vault-automatic-backups](../changes/CHG-2026-12-06-vault-automatic-backups.md)).
The host can write these backups but cannot read them: the private key is
only in KeePassXC.

| Where | Path |
|---|---|
| Settings, credential, script | `~/.config/kif-vault-backup/` (mode 0700) |
| Spool (30 days, newest 8 always kept) | `~/.local/share/kif-vault-backup/` |
| USB copy | `vault_backup_usb_dir`, e.g. `<USB mount>/kif-vault/auto/` |
| Metrics | `vault-backup.prom` in the node_exporter textfile directory |

## Look at it

```bash
systemctl --user list-timers kif-vault-backup.timer
journalctl --user -u kif-vault-backup.service -n 30
cat ~/.local/share/kubernetes-in-finance/monitoring/textfile/vault-backup.prom
ls -l ~/.local/share/kif-vault-backup/
```

Run one now (for example after any Vault change):

```bash
systemctl --user start kif-vault-backup.service
```

## `VaultBackupStale`: no backup has succeeded for 13 hours

The job runs but fails. Read the journal (above); the last lines name the
step:

| Message | Cause | Fix |
|---|---|---|
| `Vault is sealed` or a 503 | Vault sealed (also `VaultSealed`) | Unseal; the next run catches up |
| `permission denied` at login | Secret ID revoked, or the host's address is outside the role's bound CIDRs | Issue a new secret ID (change record, step 2) |
| `invalid role or secret ID` | Credential files replaced or empty | The same |
| `No public key` or `unusable public key` | Backup key missing or expired in `~/.config/kif-vault-backup/gnupg` | Re-run `19-vault-backup.yml` with the public key |
| `snapshot is empty` | Vault returned nothing | Check `vault status`; take a manual backup with the restore drill's `backup` |

## `VaultBackupUnknown`: the job hasn't reported for 13 hours

The measurement stopped, not necessarily the backups. Check that the timer
is enabled (`list-timers` above) and that the user session is running
(user timers stop when the user's systemd instance stops). Re-enable with
`systemctl --user enable --now kif-vault-backup.timer`, or re-run
`19-vault-backup.yml`.

## `VaultBackupNotOnUsb`: no backup on the USB disk for 7 days

The backups exist only on the host's own disk. Plug the USB disk in; the
next run copies every backup it missed and checks each copy's SHA-256. If
the disk is mounted somewhere new, set `vault_backup_usb_dir` and re-run
the playbook.

## Restore an automatic backup

Use the [restore drill](vault-restore-drill.md) with the private key from
KeePassXC, in a gpg home that lives in RAM only:

```bash
export GNUPGHOME="$(mktemp -d -p /dev/shm)"
gpg --import          # paste the private key from KeePassXC, then Ctrl-D
scripts/drills/vault-restore-drill.sh restore <USB mount>/kif-vault/auto/kif-vault-auto-<time>.snap.gpg
gpgconf --kill gpg-agent; rm -rf "$GNUPGHOME"; unset GNUPGHOME
```

gpg asks for the private key's passphrase (KeePassXC) instead of a backup
passphrase. The drill then asks for 3 unseal shares and a login, as usual.
