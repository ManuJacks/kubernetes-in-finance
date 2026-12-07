#!/usr/bin/env bash
# Automatic Vault backup (ADR-009, CHG-2026-12-06-vault-automatic-backups).
#
# 1. Log in with the vault-backup AppRole (it can take a snapshot, nothing else).
# 2. Save a Raft snapshot. The plaintext exists only in $VAULT_BACKUP_TMPDIR (RAM).
# 3. Encrypt it with gpg to the backup PUBLIC key. The private key is only in
#    KeePassXC, so this host can write backups but cannot read them.
# 4. Write it and its SHA-256 to the spool, then copy new files to the USB disk
#    when it is mounted, and check the copies.
# 5. Prune automatic backups older than the retention, always keeping the
#    newest few.
# 6. Write metrics for node_exporter's textfile collector, also on failure.
#
# Settings (environment; the systemd unit reads them from backup.env):
#   VAULT_ADDR                   e.g. https://vault.kif.io:8200
#   VAULT_BACKUP_ROLE_ID_FILE    file with the AppRole role ID
#   VAULT_BACKUP_SECRET_ID_FILE  file with the AppRole secret ID (mode 0600)
#   VAULT_BACKUP_GNUPGHOME       gpg home holding only the backup public key
#   VAULT_BACKUP_RECIPIENT       fingerprint of the backup public key
#   VAULT_BACKUP_SPOOL           local directory for the encrypted backups
#   VAULT_BACKUP_USB_DIR         directory on the USB disk; skipped when absent
#   VAULT_BACKUP_RETENTION_DAYS  default 30
#   VAULT_BACKUP_KEEP_MIN        newest backups always kept, default 8
#   VAULT_BACKUP_TMPDIR          default /dev/shm
#   TEXTFILE_DIR                 node_exporter textfile directory
#
# Nothing secret is printed or passed on a command line: the secret ID goes
# to vault on stdin, and the token stays in this process's environment.

set -euo pipefail
umask 077

: "${VAULT_ADDR:?}" "${VAULT_BACKUP_ROLE_ID_FILE:?}" "${VAULT_BACKUP_SECRET_ID_FILE:?}"
: "${VAULT_BACKUP_GNUPGHOME:?}" "${VAULT_BACKUP_RECIPIENT:?}" "${VAULT_BACKUP_SPOOL:?}"
: "${TEXTFILE_DIR:?}"
usb_dir="${VAULT_BACKUP_USB_DIR:-}"
retention_days="${VAULT_BACKUP_RETENTION_DAYS:-30}"
keep_min="${VAULT_BACKUP_KEEP_MIN:-8}"
tmp_dir="${VAULT_BACKUP_TMPDIR:-/dev/shm}"
spool="$VAULT_BACKUP_SPOOL"
usb_state="$spool/.usb-newest"   # epoch of the newest backup known to be on the USB disk

log() { printf '%s %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }

newest_epoch() { # dir: epoch of the newest automatic backup in it, or 0
  local f
  f="$(find "$1" -maxdepth 1 -name 'kif-vault-auto-*.snap.gpg' -printf '%T@ %p\n' 2>/dev/null | sort -n | tail -n 1)"
  f="${f%% *}"                     # "<epoch>.<fraction>"
  [[ -n "$f" ]] && echo "${f%%.*}" || echo 0   # truncate: never a time in the future
}

write_metrics() { # success(0|1)
  local tmp now files usb_newest=0
  [[ -d "$TEXTFILE_DIR" ]] || { log "textfile directory not found; metrics not written"; return 0; }
  now="$(date +%s)"
  files="$(find "$spool" -maxdepth 1 -name 'kif-vault-auto-*.snap.gpg' | wc -l)"
  [[ -s "$usb_state" ]] && usb_newest="$(<"$usb_state")"
  tmp="$(mktemp "$TEXTFILE_DIR/.vault-backup.XXXXXX")"
  cat >"$tmp" <<EOF
# HELP vault_backup_last_run_timestamp_seconds When the automatic Vault backup last ran.
# TYPE vault_backup_last_run_timestamp_seconds gauge
vault_backup_last_run_timestamp_seconds $now
# HELP vault_backup_last_run_success Whether the last run made a backup (1) or not (0).
# TYPE vault_backup_last_run_success gauge
vault_backup_last_run_success $1
# HELP vault_backup_last_success_timestamp_seconds When the newest automatic backup in the spool was written.
# TYPE vault_backup_last_success_timestamp_seconds gauge
vault_backup_last_success_timestamp_seconds $(newest_epoch "$spool")
# HELP vault_backup_usb_newest_timestamp_seconds When the newest backup that is on the USB disk was written.
# TYPE vault_backup_usb_newest_timestamp_seconds gauge
vault_backup_usb_newest_timestamp_seconds $usb_newest
# HELP vault_backup_spool_files Automatic backups in the local spool.
# TYPE vault_backup_spool_files gauge
vault_backup_spool_files $files
EOF
  chmod 0644 "$tmp"
  mv "$tmp" "$TEXTFILE_DIR/vault-backup.prom"
}

prune() { # dir
  local f
  find "$1" -maxdepth 1 -name 'kif-vault-auto-*.snap.gpg' -printf '%T@ %p\n' | sort -rn \
    | tail -n +"$((keep_min + 1))" | cut -d' ' -f2- | while IFS= read -r f; do
      if [[ -n "$(find "$f" -mtime +"$retention_days")" ]]; then
        rm -f -- "$f" "$f.sha256"
        log "pruned $(basename "$f")"
      fi
    done
}

copy_to_usb() {
  local f name
  if [[ -z "$usb_dir" || ! -d "$usb_dir" || ! -w "$usb_dir" ]]; then
    log "USB directory not available; backups stay in the spool until it is"
    return 0
  fi
  for f in "$spool"/kif-vault-auto-*.snap.gpg; do
    [[ -e "$f" ]] || continue
    name="$(basename "$f")"
    [[ -e "$usb_dir/$name" ]] && continue
    cp -- "$f" "$usb_dir/.$name.tmp" && cp -- "$f.sha256" "$usb_dir/$name.sha256"
    mv -- "$usb_dir/.$name.tmp" "$usb_dir/$name"
    (cd "$usb_dir" && sha256sum --quiet --check "$name.sha256") || { log "USB copy of $name failed its check"; return 1; }
    log "copied $name to the USB disk"
  done
  newest_epoch "$usb_dir" >"$usb_state"
  prune "$usb_dir"
}

# --- Run ----------------------------------------------------------------------
mkdir -p "$spool"
exec 9>"$spool/.lock"
flock -n 9 || { log "another backup is running"; exit 0; }

success=0
plain=""
cleanup() {
  [[ -n "$plain" && -e "$plain" ]] && shred -u -- "$plain"
  # Logged either way, so the journal shows the token was revoked (CHG test
  # V1). A failed revoke does not fail the backup: the token expires within
  # 5 minutes (token_max_ttl) regardless.
  if [[ -n "${VAULT_TOKEN:-}" ]]; then
    if vault token revoke -self >/dev/null 2>&1; then
      log "token revoked"
    else
      log "token revoke failed; it expires within 5 minutes"
    fi
  fi
  write_metrics "$success"
}
trap cleanup EXIT

log "logging in to $VAULT_ADDR as AppRole vault-backup"
VAULT_TOKEN="$(printf '%s' "$(<"$VAULT_BACKUP_SECRET_ID_FILE")" \
  | vault write -field=token auth/approle/login role_id="$(<"$VAULT_BACKUP_ROLE_ID_FILE")" secret_id=-)"
export VAULT_TOKEN

ts="$(date -u +%Y%m%dT%H%M%SZ)"
name="kif-vault-auto-$ts.snap.gpg"
plain="$(mktemp -p "$tmp_dir" kif-vault-backup.XXXXXX)"
log "saving Raft snapshot (plaintext in $tmp_dir only)"
vault operator raft snapshot save "$plain"
[[ -s "$plain" ]] || { log "snapshot is empty"; exit 1; }

log "encrypting to the backup public key"
gpg --homedir "$VAULT_BACKUP_GNUPGHOME" --batch --quiet --yes --trust-model always \
  --recipient "$VAULT_BACKUP_RECIPIENT" --output "$spool/.$name.tmp" --encrypt "$plain"
shred -u -- "$plain"; plain=""
mv -- "$spool/.$name.tmp" "$spool/$name"
(cd "$spool" && sha256sum "$name" >"$name.sha256")
log "wrote $name ($(stat -c %s "$spool/$name") bytes)"
success=1

# A failed USB copy doesn't undo the backup; VaultBackupNotOnUsb reports it.
copy_to_usb || log "USB copy failed; will retry next run"
prune "$spool"
