#!/usr/bin/env python3
"""Reference ledger: the smallest workload with a financial service's
correctness duties (CHG-2026-12-05-reference-ledger).

- **Idempotent:** every transfer carries an Idempotency-Key. A retry with
  the same key and body returns the original result and moves no money
  again. The same key with a different body is refused (409).
- **Durable:** a transfer, its idempotency record and its audit entry are
  one SQLite transaction (WAL, synchronous=FULL). A 201 means it is on disk.
  A crash before the commit leaves no trace, and the client's retry applies
  it once.
- **Conserving:** double entry. Money moves between accounts and is never
  created. Balances may not go negative.
- **Auditable:** an append-only audit log, each entry hashing the previous
  one. Editing or deleting a past entry breaks the chain, and
  GET /audit/verify finds where.

Standard library only, to keep memory small (the lab host has about 2 GiB
to spare). One writer: run one replica.

Environment: LEDGER_DB (path), LEDGER_PORT (8080), LEDGER_SEED_ACCOUNTS
("acc-a:100000,acc-b:0": opening balances in minor units, applied once).
"""

import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GENESIS = "0" * 64
KEY = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
ACCOUNT = re.compile(r"^[a-z0-9-]{1,64}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY,
  balance INTEGER NOT NULL CHECK (balance >= 0)
);
CREATE TABLE IF NOT EXISTS transfers (
  id TEXT PRIMARY KEY,
  idempotency_key TEXT NOT NULL UNIQUE,
  request_hash TEXT NOT NULL,
  source TEXT NOT NULL REFERENCES accounts(id),
  target TEXT NOT NULL REFERENCES accounts(id),
  amount INTEGER NOT NULL CHECK (amount > 0),
  response TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  event TEXT NOT NULL,
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);
"""


class Refused(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def chain_hash(prev_hash, event):
    return hashlib.sha256((prev_hash + event).encode()).hexdigest()


class Ledger:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def _audit(self, event):
        row = self.db.execute("SELECT hash FROM audit ORDER BY seq DESC LIMIT 1").fetchone()
        prev = row[0] if row else GENESIS
        text = canonical(event)
        self.db.execute(
            "INSERT INTO audit (event, prev_hash, hash) VALUES (?, ?, ?)", (text, prev, chain_hash(prev, text))
        )

    def seed(self, balances):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                for account, amount in balances.items():
                    cur = self.db.execute(
                        "INSERT OR IGNORE INTO accounts (id, balance) VALUES (?, ?)", (account, amount)
                    )
                    if cur.rowcount:
                        self._audit({"type": "account_opened", "account": account, "balance": amount})
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def transfer(self, key, body):
        """Return (status, response). Raises Refused."""
        if not KEY.match(key or ""):
            raise Refused(400, "Idempotency-Key header: 8-128 characters of [A-Za-z0-9._:-]")
        try:
            source, target, amount = body["from"], body["to"], body["amount_minor"]
        except (KeyError, TypeError):
            raise Refused(400, "body needs from, to, amount_minor") from None
        if not (isinstance(source, str) and isinstance(target, str) and ACCOUNT.match(source) and ACCOUNT.match(target)):
            raise Refused(400, "from and to are account ids")
        if source == target:
            raise Refused(400, "from and to must differ")
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            raise Refused(400, "amount_minor is a positive integer (minor units)")
        request_hash = hashlib.sha256(canonical({"from": source, "to": target, "amount_minor": amount}).encode()).hexdigest()

        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                prior = self.db.execute(
                    "SELECT request_hash, response FROM transfers WHERE idempotency_key = ?", (key,)
                ).fetchone()
                if prior:
                    self.db.execute("ROLLBACK")
                    if prior[0] != request_hash:
                        raise Refused(409, "Idempotency-Key already used with a different request")
                    return 200, json.loads(prior[1])
                balances = dict(
                    self.db.execute("SELECT id, balance FROM accounts WHERE id IN (?, ?)", (source, target)).fetchall()
                )
                if source not in balances or target not in balances:
                    raise Refused(404, "unknown account")
                if balances[source] < amount:
                    raise Refused(422, "insufficient funds")
                transfer_id = str(uuid.uuid4())
                response = {"id": transfer_id, "from": source, "to": target, "amount_minor": amount}
                self.db.execute("UPDATE accounts SET balance = balance - ? WHERE id = ?", (amount, source))
                self.db.execute("UPDATE accounts SET balance = balance + ? WHERE id = ?", (amount, target))
                self.db.execute(
                    "INSERT INTO transfers VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (transfer_id, key, request_hash, source, target, amount, canonical(response)),
                )
                self._audit({"type": "transfer", "idempotency_key": key, **response})
                self.db.execute("COMMIT")
                return 201, response
            except BaseException:
                if self.db.in_transaction:
                    self.db.execute("ROLLBACK")
                raise

    def balance(self, account):
        row = self.db.execute("SELECT balance FROM accounts WHERE id = ?", (account,)).fetchone()
        if not row:
            raise Refused(404, "unknown account")
        return {"account": account, "balance_minor": row[0]}

    def totals(self):
        accounts, total = self.db.execute("SELECT COUNT(*), COALESCE(SUM(balance), 0) FROM accounts").fetchone()
        transfers = self.db.execute("SELECT COUNT(*) FROM transfers").fetchone()[0]
        return {"accounts": accounts, "total_minor": total, "transfers": transfers}

    def verify(self):
        prev = GENESIS
        count = 0
        for seq, event, prev_hash, digest in self.db.execute("SELECT seq, event, prev_hash, hash FROM audit ORDER BY seq"):
            if prev_hash != prev or chain_hash(prev, event) != digest:
                return {"valid": False, "entries": count, "broken_at_seq": seq}
            prev = digest
            count += 1
        return {"valid": True, "entries": count, "head": prev}


def make_handler(ledger):
    class Handler(BaseHTTPRequestHandler):
        server_version = "kif-ledger"

        def _send(self, status, body):
            data = (canonical(body) + "\n").encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _guard(self, action):
            try:
                self._send(*action())
            except Refused as err:
                self._send(err.status, {"error": str(err)})

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/healthz", "/readyz"):
                return self._guard(lambda: (200, {"ok": True}))
            if path.startswith("/accounts/"):
                return self._guard(lambda: (200, ledger.balance(path[len("/accounts/"):])))
            if path == "/totals":
                return self._guard(lambda: (200, ledger.totals()))
            if path == "/audit/verify":
                return self._guard(lambda: (200, ledger.verify()))
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/transfers":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4096:
                return self._send(413, {"error": "body too large"})
            try:
                body = json.loads(self.rfile.read(length) or b"null")
            except ValueError:
                return self._send(400, {"error": "body is not JSON"})
            self._guard(lambda: ledger.transfer(self.headers.get("Idempotency-Key"), body))

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    return Handler


def parse_seed(text):
    seed = {}
    for item in filter(None, (text or "").split(",")):
        account, amount = item.split(":")
        seed[account.strip()] = int(amount)
    return seed


def main():
    ledger = Ledger(os.environ.get("LEDGER_DB", "/data/ledger.db"))
    ledger.seed(parse_seed(os.environ.get("LEDGER_SEED_ACCOUNTS", "")))
    port = int(os.environ.get("LEDGER_PORT", "8080"))
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(ledger))
    print(f"ledger listening on {port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
