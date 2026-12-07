"""Automatic Vault backups (ADR-009, CHG-2026-12-06-vault-automatic-backups).

Runs scripts/vault-backup.sh end to end against a fake `vault` command and a
throwaway gpg key: the backup must decrypt to the snapshot with the private
key, the secret ID must never reach a command line, and the metrics must tell
the alerts the truth on success and on failure."""

import os
import re
import shutil
import subprocess
import time
import uuid

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "scripts", "vault-backup.sh")
# Made at run time, so no credential-like literal sits in the repository (gitleaks).
SECRET_ID = "-".join(["fake", "approle", uuid.uuid4().hex])
SNAPSHOT = b"raft-snapshot-bytes\x00\x01\x02" * 100

FAKE_VAULT = r"""#!/usr/bin/env bash
# Records each call's argv; behaves like the few vault commands the script uses.
printf '%s\n' "$*" >> "$FAKE_VAULT_LOG"
case "$1 $2" in
  "write -field=token")
    [[ "${FAKE_VAULT_FAIL:-}" == login ]] && { echo "permission denied" >&2; exit 2; }
    [[ "$(cat)" == "$FAKE_SECRET_ID" ]] || { echo "bad secret id" >&2; exit 2; }
    echo "hvs.faketoken" ;;
  "operator raft")
    [[ "${FAKE_VAULT_FAIL:-}" == snapshot ]] && { echo "Vault is sealed" >&2; exit 2; }
    [[ "$VAULT_TOKEN" == hvs.faketoken ]] || exit 2
    cp "$FAKE_SNAPSHOT" "$5" ;;
  "token revoke")
    [[ "${FAKE_VAULT_FAIL:-}" == revoke ]] && { echo "connection refused" >&2; exit 2; }
    echo "revoked" >> "$FAKE_VAULT_LOG" ;;
  *) exit 1 ;;
esac
"""

pytestmark = pytest.mark.skipif(not shutil.which("gpg"), reason="needs gpg")


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    """A throwaway key pair: a private home (the KeePassXC side) and a
    public-only home (what the host gets)."""
    base = tmp_path_factory.mktemp("gpg")
    private, public = base / "private", base / "public"
    private.mkdir(mode=0o700)
    public.mkdir(mode=0o700)
    gpg = ["gpg", "--batch", "--quiet", "--pinentry-mode", "loopback", "--passphrase", ""]
    subprocess.run(gpg + ["--homedir", private, "--quick-gen-key", "kif-vault-backup-test", "default", "default", "never"], check=True)
    listing = subprocess.run(["gpg", "--homedir", private, "--with-colons", "--list-keys"], check=True, capture_output=True, text=True).stdout
    fpr = re.search(r"^fpr:+([0-9A-F]{40}):", listing, re.M).group(1)
    pub = subprocess.run(["gpg", "--homedir", private, "--armor", "--export", fpr], check=True, capture_output=True).stdout
    subprocess.run(["gpg", "--homedir", public, "--batch", "--quiet", "--import"], input=pub, check=True)
    return {"private": private, "public": public, "fpr": fpr}


@pytest.fixture
def env(tmp_path, keys):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "vault").write_text(FAKE_VAULT)
    (bin_dir / "vault").chmod(0o755)
    (tmp_path / "snapshot").write_bytes(SNAPSHOT)
    (tmp_path / "role-id").write_text("role-1234\n")
    (tmp_path / "secret-id").write_text(SECRET_ID + "\n")
    for d in ("spool", "usb", "textfile", "shm"):
        (tmp_path / d).mkdir()
    return dict(
        os.environ,
        PATH=f"{bin_dir}:{os.environ['PATH']}",
        FAKE_VAULT_LOG=str(tmp_path / "vault.log"),
        FAKE_SECRET_ID=SECRET_ID,
        FAKE_SNAPSHOT=str(tmp_path / "snapshot"),
        VAULT_ADDR="https://vault.example.invalid:8200",
        VAULT_BACKUP_ROLE_ID_FILE=str(tmp_path / "role-id"),
        VAULT_BACKUP_SECRET_ID_FILE=str(tmp_path / "secret-id"),
        VAULT_BACKUP_GNUPGHOME=str(keys["public"]),
        VAULT_BACKUP_RECIPIENT=keys["fpr"],
        VAULT_BACKUP_SPOOL=str(tmp_path / "spool"),
        VAULT_BACKUP_USB_DIR=str(tmp_path / "usb"),
        VAULT_BACKUP_TMPDIR=str(tmp_path / "shm"),
        TEXTFILE_DIR=str(tmp_path / "textfile"),
    )


def run(env, **extra):
    return subprocess.run(["bash", SCRIPT], env={**env, **extra}, capture_output=True, text=True)


def metrics(env):
    text = open(os.path.join(env["TEXTFILE_DIR"], "vault-backup.prom")).read()
    return {m[0]: float(m[1]) for m in re.findall(r"^(vault_backup_\w+) (\S+)$", text, re.M)}


def backups(directory):
    return sorted(f for f in os.listdir(directory) if f.endswith(".snap.gpg"))


def test_backup_decrypts_to_the_snapshot_only_with_the_private_key(env, keys):
    result = run(env)
    assert result.returncode == 0, result.stderr
    [name] = backups(env["VAULT_BACKUP_SPOOL"])
    path = os.path.join(env["VAULT_BACKUP_SPOOL"], name)
    plain = subprocess.run(["gpg", "--homedir", keys["private"], "--batch", "--quiet", "--decrypt", path], check=True, capture_output=True).stdout
    assert plain == SNAPSHOT
    # The host's own gpg home has only the public key: it cannot read its backups.
    assert subprocess.run(["gpg", "--homedir", keys["public"], "--batch", "--quiet", "--decrypt", path], capture_output=True).returncode != 0
    subprocess.run(["sha256sum", "--check", "--quiet", name + ".sha256"], cwd=env["VAULT_BACKUP_SPOOL"], check=True)


def test_secret_id_never_reaches_a_command_line_and_the_token_is_revoked(env):
    assert run(env).returncode == 0
    log = open(env["FAKE_VAULT_LOG"]).read()
    assert SECRET_ID not in log and "hvs.faketoken" not in log
    assert "token revoke -self" in log and "revoked" in log


def test_the_journal_shows_whether_the_token_was_revoked(env):
    ok = run(env)
    assert ok.returncode == 0 and "token revoked" in ok.stdout
    # A failed revoke is visible, but the backup it follows still counts.
    failed = run(env, FAKE_VAULT_FAIL="revoke")
    assert failed.returncode == 0
    assert "token revoke failed" in failed.stdout and "token revoked" not in failed.stdout
    assert metrics(env)["vault_backup_last_run_success"] == 1


def test_no_plaintext_is_left_behind(env):
    assert run(env).returncode == 0
    assert os.listdir(env["VAULT_BACKUP_TMPDIR"]) == []
    assert run(env, FAKE_VAULT_FAIL="snapshot").returncode != 0
    assert os.listdir(env["VAULT_BACKUP_TMPDIR"]) == []


def test_success_copies_to_usb_and_reports_fresh_metrics(env):
    before = time.time()
    assert run(env).returncode == 0
    assert backups(env["VAULT_BACKUP_USB_DIR"]) == backups(env["VAULT_BACKUP_SPOOL"])
    m = metrics(env)
    assert m["vault_backup_last_run_success"] == 1
    assert m["vault_backup_last_success_timestamp_seconds"] >= before - 2
    assert m["vault_backup_usb_newest_timestamp_seconds"] >= before - 2
    assert m["vault_backup_spool_files"] == 1


@pytest.mark.parametrize("failure", ["login", "snapshot"])
def test_a_failed_run_is_reported_and_keeps_the_last_success(env, failure):
    assert run(env).returncode == 0
    first = metrics(env)["vault_backup_last_success_timestamp_seconds"]
    time.sleep(1.1)
    assert run(env, FAKE_VAULT_FAIL=failure).returncode != 0
    m = metrics(env)
    assert m["vault_backup_last_run_success"] == 0
    assert m["vault_backup_last_success_timestamp_seconds"] == first
    assert m["vault_backup_last_run_timestamp_seconds"] > first
    assert len(backups(env["VAULT_BACKUP_SPOOL"])) == 1


def test_without_the_usb_disk_the_backup_still_succeeds_and_usb_age_stays(env):
    assert run(env, VAULT_BACKUP_USB_DIR=env["VAULT_BACKUP_USB_DIR"] + "-unmounted").returncode == 0
    m = metrics(env)
    assert m["vault_backup_last_run_success"] == 1
    assert m["vault_backup_usb_newest_timestamp_seconds"] == 0
    # When the disk comes back, the next run copies everything it missed.
    time.sleep(1.1)
    assert run(env).returncode == 0
    assert len(backups(env["VAULT_BACKUP_USB_DIR"])) == 2


def test_old_backups_are_pruned_but_the_newest_are_always_kept(env):
    spool = env["VAULT_BACKUP_SPOOL"]
    old = time.time() - 40 * 86400
    for i in range(12):
        name = f"kif-vault-auto-202610{i + 10:02d}T000000Z.snap.gpg"
        for f in (name, name + ".sha256"):
            open(os.path.join(spool, f), "w").close()
            os.utime(os.path.join(spool, f), (old + i, old + i))
    assert run(env, VAULT_BACKUP_USB_DIR="").returncode == 0
    left = backups(spool)
    assert len(left) == 8  # the new one plus the 7 newest old ones
    assert "kif-vault-auto-20261010T000000Z.snap.gpg" not in left
    assert all(os.path.exists(os.path.join(spool, f + ".sha256")) for f in left)


def test_plays_without_become_override_the_inventory():
    # ansible/inventory sets ansible_become: true for all hosts, and an
    # inventory variable outranks the play keyword `become: false`. Playbook
    # 19 shipped without the override and failed with "sudo: a password is
    # required". Every play that means to run without sudo must also set the
    # play variable, which outranks the inventory.
    import glob

    import yaml

    missing = []
    for path in sorted(glob.glob(os.path.join(ROOT, "ansible", "playbooks", "*.yml"))):
        with open(path, encoding="utf-8") as handle:
            plays = yaml.safe_load(handle) or []
        for play in plays:
            if isinstance(play, dict) and play.get("become") is False:
                if (play.get("vars") or {}).get("ansible_become") is not False:
                    missing.append(f"{os.path.basename(path)}: {play.get('name')}")
    assert missing == []
