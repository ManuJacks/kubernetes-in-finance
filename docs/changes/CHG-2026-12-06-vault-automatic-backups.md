# CHG-2026-12-06: automatic Vault backups every 6 hours

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-009](../decisions/ADR-009-vault-availability.md) (one Vault node accepted; automatic backups decided); [DR plan](../dr/DR-PLAN-full-platform.md) gap T4 (the backup can be older than the last Vault change); [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md) (the "unknown" alert lesson); [runbook](../runbooks/vault-automatic-backups.md) |
| Configuration items | `scripts/vault-backup.sh`; role `vault-backup`, playbook `19-vault-backup.yml` (user units `kif-vault-backup.service` and `.timer`, `~/.config/kif-vault-backup/`); `vault/policies/vault-backup.hcl`; Vault: policy `vault-backup`, AppRole `vault-backup`; `monitoring/prometheus/rules/vault-backup.yml` |
| Implemented by | The platform owner: Vault-side steps by hand (ADR-007), then the playbook. Runs as the owner's user; **no sudo** |
| Risk | **Low.** Nothing restarts Vault, so nothing can seal it. A new credential exists on the host, and it can only take a snapshot, which opens only with 3 of 5 unseal shares (never on the host). Load: one snapshot of about 40 KB every 6 hours |
| Error budget at approval | **Exhausted**, −99.3 min (2026-12-06 17:04Z). Allowed under freeze exception 3: off the API path (Vault runs on the host, outside the Kubernetes API's path), and undone in one step (disable the timer) |
| Requested by | Platform owner, 2026-12-06 ("Can we not backup vault regularly ... so we mitigate this risk?", then "make the backup pr"); prepared by Claude |
| Status | **Implemented 2026-12-07** by the owner (steps 1 to 5). V1, V2, V3, V5, V6 pass; **open: V4 (restore drill; its 2026-12-19 date has passed)**. See Implementation record |

## Justification

ADR-009 accepts one Vault node. That risks downtime, which is accepted, and
data, which is not. Every Vault backup so far was taken by hand, with the
operator logged in and typing a passphrase. Three exist (2026-11-27, 11-29
and 12-05); before the 12-05 drill the newest was six days old. DR gap T4
is that a restore can bring back data older than the last Vault change.

After this change, Vault loses at most 6 hours of changes.

## What was built

| Part | What it does | Evidence before merge |
|---|---|---|
| `scripts/vault-backup.sh` | Logs in with the AppRole (secret ID on stdin, never on a command line), saves a snapshot to RAM, encrypts it to the backup public key, writes it and its SHA-256 to the spool, copies new files to the USB disk and checks them, prunes after 30 days (newest 8 always kept), writes metrics even when it fails, revokes its token | `tests/test_vault_backup.py`, 8 tests in CI against a fake `vault` and a throwaway key: decrypts only with the private key; the secret ID never reaches a command line; no plaintext left, even on failure; a failed run keeps the last success time; without the USB disk the backup still succeeds and the missed copies follow; pruning keeps the newest |
| Role `vault-backup`, `19-vault-backup.yml` | Installs the script, settings (0600) and user timer (every 6 hours, `Persistent=true`, so a run missed in suspend happens on wake). Refuses to run unless both credential files are mode 0600, and **refuses if a private key is in the backup's gpg home** | ansible-lint (production profile); syntax check; on this host: `--check` changed nothing, a real run against a throwaway home installed everything and was idempotent, and a planted private key made it stop |
| `vault/policies/vault-backup.hcl` | `read` on `sys/storage/raft/snapshot`, nothing else | Reviewed here; applied by the owner (step 2) |
| `rules/vault-backup.yml` | `VaultBackupStale`, `VaultBackupUnknown`, `VaultBackupNotOnUsb` (all tickets) | `promtool` tests: stale only while the job reports; a silent job is "unknown", never "stale"; no metrics at all is "unknown"; USB copy older than 7 days. `amtool` route test. ADR-006 inventory |

Why tickets: Vault's data is still live while a backup is late, and the
usual cause, a sealed Vault, already pages as `VaultSealed`.

## Implementation (owner)

**1. Backup key pair** (once). Generated in RAM; the private key goes only
to KeePassXC:

```bash
export GNUPGHOME="$(mktemp -d -p /dev/shm)"
gpg --quick-gen-key 'KIF Vault backup' default default never   # choose a passphrase; store it in KeePassXC
gpg --armor --export-secret-keys        # paste into KeePassXC (KIF Infrastructure/Vault backup key)
mkdir -m 700 -p ~/.config/kif-vault-backup
gpg --armor --export > ~/.config/kif-vault-backup/backup-public.asc
gpg --with-colons --list-keys | awk -F: '/^fpr/{print $10; exit}'   # the fingerprint, for step 3
gpgconf --kill gpg-agent; rm -rf "$GNUPGHOME"; unset GNUPGHOME
```

**2. Vault side** (as `kif-admin`, `VAULT_ADDR=https://vault.kif.io:8200`):

```bash
vault policy write vault-backup vault/policies/vault-backup.hcl
vault auth list | grep -q '^approle/' || vault auth enable approle
vault write auth/approle/role/vault-backup \
  token_policies=vault-backup token_ttl=5m token_max_ttl=5m \
  secret_id_bound_cidrs=10.97.3.1/32,127.0.0.1/32 \
  token_bound_cidrs=10.97.3.1/32,127.0.0.1/32 \
  secret_id_ttl=0 secret_id_num_uses=0
vault read -field=role_id auth/approle/role/vault-backup/role-id > ~/.config/kif-vault-backup/role-id
(umask 077; vault write -f -field=secret_id auth/approle/role/vault-backup/secret-id > ~/.config/kif-vault-backup/secret-id)
chmod 600 ~/.config/kif-vault-backup/role-id ~/.config/kif-vault-backup/secret-id
```

The secret ID does not expire, and is rotated if it may have leaked
(re-run the last two commands, then destroy the old secret ID). An expiring
secret ID would make backups stop silently on a date; here,
`VaultBackupStale` would catch it, but there is no reason to schedule that
failure.

**3. Install** (no sudo). Create the USB directory first, then `--check`:

```bash
mkdir -p "<USB mount>/kif-vault/auto"
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/19-vault-backup.yml --check --diff \
  -e vault_backup_gpg_public_key=$HOME/.config/kif-vault-backup/backup-public.asc \
  -e vault_backup_gpg_recipient=<fingerprint> \
  -e vault_backup_usb_dir="<USB mount>/kif-vault/auto"
# then the same without --check --diff
```

**4. First run:** `systemctl --user start kif-vault-backup.service`, then
the checks in the [runbook](../runbooks/vault-automatic-backups.md#look-at-it).

**5. Alerts:** run `13-monitoring.yml` **after** step 4, so
`VaultBackupUnknown` doesn't fire for a job that hasn't run yet.

## Test plan

| # | Test | Pass when |
|---|---|---|
| V1 | First run (step 4) | One `kif-vault-auto-*.snap.gpg` with `.sha256` in the spool and on the USB disk; `vault_backup_last_run_success 1`; the journal shows the token revoked without error |
| V2 | The host cannot read its backup | `gpg --homedir ~/.config/kif-vault-backup/gnupg --decrypt <file>` fails with "No secret key" |
| V3 | The credential can't read secrets | Log in as the AppRole by hand and run `vault kv get secret/production-debug/application/smoke-test`: 403 |
| V4 | The backup restores | The restore drill on the newest automatic backup, with the private key from KeePassXC ([runbook](../runbooks/vault-automatic-backups.md#restore-an-automatic-backup)): all checks pass |
| V5 | The timer runs by itself and after a suspend | `list-timers` shows the next run; after a suspend across a scheduled time, a run within minutes of waking |
| V6 | Alerts loaded | `VaultBackupStale`, `VaultBackupUnknown`, `VaultBackupNotOnUsb` in `/api/v1/rules`, health `ok`, inactive |

## Backout

```bash
systemctl --user disable --now kif-vault-backup.timer
vault delete auth/approle/role/vault-backup
vault policy delete vault-backup
```

Then revert this change's pull request, so the alert rules go with the next
`13-monitoring.yml`. The backups already taken stay where they are, and the
private key in KeePassXC still opens them.

## Defects found during implementation

| Date | Step | What happened | Fix |
|---|---|---|---|
| 2026-12-06 | 3 (`--check`) | Gathering Facts failed with `sudo: a password is required`. The inventory sets `ansible_become: true` for all hosts, which outranks the play keyword `become: false`, so the play still tried sudo. Nothing was changed. | Playbook 19 sets the play variable `ansible_become: false`, as playbook 13 does. A test now fails if any `become: false` play lacks it. Rerun step 3. |

| 2026-12-07 | 4 (V1) | The script revoked the token but hid the result, so the journal could not show what V1 asks for, and a failed revoke would have gone unseen. Exposure was small: the token expires within 5 minutes. | The journal now says `token revoked` or `token revoke failed; it expires within 5 minutes`. A failed revoke does not fail the backup. Tested both ways. |

## Implementation record

Steps 1 to 5 done by the owner by 2026-12-07 01:48Z. Checks by Claude
(read-only, on the host) unless marked as the owner's.

| Test | UTC | Result |
|---|---|---|
| V1 | 12-07 01:48, 03:14 | **Pass.** At 01:48 all but the revoke line (defect above). At 03:14, after the fix was deployed (playbook 19, 1 change), a run started by hand logged `wrote kif-vault-auto-20261207T031437Z.snap.gpg` (46,302 bytes), `copied ... to the USB disk` and `token revoked`; result `success`. The first run: `kif-vault-auto-20261207T014846Z.snap.gpg`, 48,418 bytes, with `.sha256`, in the spool and on the USB disk. The USB copy passes `sha256sum -c` and is byte-identical to the spool copy. Metrics: `last_run_success 1`, `spool_files 1`, USB timestamp equal to the backup's. The journal shows login, snapshot, encryption, write and USB copy, but not the revoke |
| V2 | 12-07 ~02:00 | **Pass.** `gpg --homedir ~/.config/kif-vault-backup/gnupg --decrypt` fails with `No secret key`. The packet is public-key encrypted (cv25519 subkey of the backup key), and the host's gpg home holds no private keys |
| V3 | 12-07, owner | **Pass.** Logged in as the AppRole (`token lookup`: `approle`, policies `default`, `vault-backup`). `vault read secret/data/production-debug/application/smoke-test`: 403 permission denied, exit 2. `token capabilities`: `deny` on that secret, `read` on `sys/storage/raft/snapshot`. Token revoked afterwards |
| V4 | | **Open and overdue** (due 2026-12-19; last restore drill 2026-12-05). The 12-05 manual backup stays on the USB disk until it passes |
| V5 | 12-28, from the journal | **Pass.** After a suspend across a scheduled time, the run starts on waking: resumed 12-25 12:08:18Z, backup written 12:08:18Z; 12-27 17:26:53Z, 17:26:54Z; 12-28 20:35:32Z, 20:35:33Z. No failed run since 12-07. `list-timers` shows the next run |
| V6 | 12-07 ~02:00 | **Pass.** `VaultBackupStale`, `VaultBackupUnknown`, `VaultBackupNotOnUsb` loaded, health `ok`, inactive; `vault_backup:last_success_age_seconds` about 580 s |

The change stays open until V4 passes.

## Not covered

- **An off-site copy** (DR gap T12). Fire or theft that takes the host and
  the USB disk together takes every backup.
- **Downtime from a sealed Vault.** That is ADR-009's accepted single point
  of failure; a backup restores data, not availability.
