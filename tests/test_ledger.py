"""Reference ledger (CHG-2026-12-05-reference-ledger): idempotency,
conservation, a tamper-evident audit log, and no lost or doubled transfer
when the process is killed mid-load."""

import concurrent.futures
import http.client
import importlib.util
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
APP = os.path.join(ROOT, "workloads", "ledger", "app", "ledger.py")
spec = importlib.util.spec_from_file_location("ledger", APP)
ledger_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger_mod)


@pytest.fixture
def ledger(tmp_path):
    led = ledger_mod.Ledger(str(tmp_path / "l.db"))
    led.seed({"acc-a": 1000, "acc-b": 0})
    return led


def body(amount=100, source="acc-a", target="acc-b"):
    return {"from": source, "to": target, "amount_minor": amount}


def test_transfer_moves_money_and_conserves_the_total(ledger):
    status, resp = ledger.transfer("key-00000001", body(300))
    assert status == 201 and resp["amount_minor"] == 300
    assert ledger.balance("acc-a")["balance_minor"] == 700
    assert ledger.balance("acc-b")["balance_minor"] == 300
    assert ledger.totals()["total_minor"] == 1000


def test_retry_with_the_same_key_replays_and_moves_nothing(ledger):
    first = ledger.transfer("key-00000002", body(100))
    again = ledger.transfer("key-00000002", body(100))
    assert first[0] == 201 and again == (200, first[1])
    assert ledger.balance("acc-a")["balance_minor"] == 900
    assert ledger.totals()["transfers"] == 1


def test_same_key_with_a_different_request_is_refused(ledger):
    ledger.transfer("key-00000003", body(100))
    with pytest.raises(ledger_mod.Refused) as err:
        ledger.transfer("key-00000003", body(200))
    assert err.value.status == 409
    assert ledger.balance("acc-a")["balance_minor"] == 900


@pytest.mark.parametrize(
    "key, payload, status",
    [
        ("short", body(), 400),
        ("key-00000004", body(0), 400),
        ("key-00000004", body(-5), 400),
        ("key-00000004", body(1.5), 400),
        ("key-00000004", body(True), 400),
        ("key-00000004", body(source="acc-a", target="acc-a"), 400),
        ("key-00000004", body(source="acc-x"), 404),
        ("key-00000004", body(5000), 422),
        ("key-00000004", {"from": "acc-a"}, 400),
    ],
)
def test_invalid_transfers_are_refused_and_change_nothing(ledger, key, payload, status):
    with pytest.raises(ledger_mod.Refused) as err:
        ledger.transfer(key, payload)
    assert err.value.status == status
    assert ledger.totals() == {"accounts": 2, "total_minor": 1000, "transfers": 0}
    assert ledger.verify()["entries"] == 2


def test_seed_is_applied_once(tmp_path):
    path = str(tmp_path / "s.db")
    ledger_mod.Ledger(path).seed({"acc-a": 1000})
    again = ledger_mod.Ledger(path)
    again.seed({"acc-a": 5000})
    assert again.balance("acc-a")["balance_minor"] == 1000
    assert again.verify()["entries"] == 1


def test_audit_chain_detects_an_edited_entry(ledger, tmp_path):
    ledger.transfer("key-00000005", body(100))
    ledger.transfer("key-00000006", body(100))
    assert ledger.verify() == {"valid": True, "entries": 4, "head": ledger.verify()["head"]}
    db = sqlite3.connect(ledger.path)
    db.execute("UPDATE audit SET event = replace(event, '\"amount_minor\":100', '\"amount_minor\":1') WHERE seq = 3")
    db.commit()
    assert ledger.verify() == {"valid": False, "entries": 2, "broken_at_seq": 3}


def test_audit_chain_detects_a_deleted_entry(ledger):
    ledger.transfer("key-00000007", body(100))
    ledger.transfer("key-00000008", body(100))
    db = sqlite3.connect(ledger.path)
    db.execute("DELETE FROM audit WHERE seq = 3")
    db.commit()
    assert ledger.verify()["valid"] is False


# --- Crash test: kill -9 under load, restart, every client retries. ---

def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start(db, port):
    env = dict(os.environ, LEDGER_DB=db, LEDGER_PORT=str(port), LEDGER_SEED_ACCOUNTS="acc-a:1000000,acc-b:0,acc-c:0")
    proc = subprocess.Popen([sys.executable, APP], env=env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return proc
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("ledger did not start")


def post(port, key, payload):
    """Retry until the server answers: what a correct client does."""
    for _ in range(600):
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("POST", "/transfers", json.dumps(payload), {"Idempotency-Key": key, "Content-Type": "application/json"})
            resp = conn.getresponse()
            return resp.status, json.loads(resp.read())
        except (OSError, http.client.HTTPException):
            time.sleep(0.05)
    raise RuntimeError(f"{key}: no answer")


def get(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", path)
    return json.loads(conn.getresponse().read())


def test_no_transfer_is_lost_or_doubled_across_a_kill_9(tmp_path):
    db, port = str(tmp_path / "crash.db"), free_port()
    proc = start(db, port)
    n = 400
    jobs = [(f"crash-{i:06d}", body(7 + i % 5, "acc-a", "acc-b" if i % 2 else "acc-c")) for i in range(n)]
    killed = {}

    def killer():
        # Kill once some transfers are committed, so it lands mid-load on any disk.
        while get_count_offline(db) < 50:
            time.sleep(0.01)
        proc.send_signal(signal.SIGKILL)
        proc.wait()
        killed["at"] = get_count_offline(db)
        killed["proc"] = start(db, port)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            kill = pool.submit(killer)
            results = list(pool.map(lambda job: post(port, *job), jobs))
            kill.result()
        # Every client retries every request once more, as after an ambiguous timeout.
        replays = [post(port, *job) for job in jobs]
        totals = get(port, "/totals")
        audit = get(port, "/audit/verify")
    finally:
        for p in (proc, killed.get("proc")):
            if p and p.poll() is None:
                p.kill()
                p.wait()

    assert 0 < killed["at"] < n, f"the kill must land mid-load (committed at kill: {killed['at']})"
    assert all(status in (200, 201) for status, _ in results)
    assert all(status == 200 for status, _ in replays), "a replay moved money again"
    assert [r for _, r in replays] == [r for _, r in results], "a replay returned a different transfer"
    assert totals == {"accounts": 3, "total_minor": 1_000_000, "transfers": n}
    assert audit["valid"] and audit["entries"] == 3 + n
    expected_a = 1_000_000 - sum(job[1]["amount_minor"] for job in jobs)
    assert get_balance_offline(db, "acc-a") == expected_a


def get_count_offline(db):
    try:
        return sqlite3.connect(db, timeout=5).execute("SELECT COUNT(*) FROM transfers").fetchone()[0]
    except sqlite3.OperationalError:  # schema not created yet
        return 0


def get_balance_offline(db, account):
    return sqlite3.connect(db).execute("SELECT balance FROM accounts WHERE id = ?", (account,)).fetchone()[0]


# --- Manifests: not deployed, and hardened for when they are. ---

import glob  # noqa: E402

import yaml  # noqa: E402

MANIFEST = os.path.join(ROOT, "workloads", "ledger", "k8s", "ledger.yaml")


def test_flux_does_not_deploy_the_ledger():
    """ADR-013 is only proposed; nothing on the cluster changes until it is accepted."""
    for path in glob.glob(os.path.join(ROOT, "kubernetes", "**", "*.yaml"), recursive=True):
        with open(path, encoding="utf-8") as handle:
            assert "workloads/ledger" not in handle.read(), path


def test_ledger_manifest_is_single_writer_and_hardened():
    with open(MANIFEST, encoding="utf-8") as handle:
        docs = {d["kind"]: d for d in yaml.safe_load_all(handle) if d}
    spec = docs["Deployment"]["spec"]
    assert spec["replicas"] == 1 and spec["strategy"]["type"] == "Recreate", "SQLite has one writer"
    pod = spec["template"]["spec"]
    container = pod["containers"][0]
    assert pod["securityContext"]["runAsNonRoot"] is True
    assert pod["automountServiceAccountToken"] is False
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["securityContext"]["capabilities"]["drop"] == ["ALL"]
    assert container["resources"]["limits"]["memory"] == "64Mi"
    # Admission (ADR-012) refuses a tag; a signed release must replace it.
    assert container["image"] == "ghcr.io/manujacks/kif-ledger:unreleased"
    assert docs["NetworkPolicy"]["spec"]["ingress"][0]["from"] == [{"podSelector": {}}]
