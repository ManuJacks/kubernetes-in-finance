#!/usr/bin/env python3
"""External dead man's switch: page when the lab host's alerting goes quiet.

Runs on a GitHub-hosted runner (.github/workflows/dead-mans-switch.yml),
outside the lab host, every 10 minutes. CHG-2026-12-05-dead-mans-switch.

The host publishes to a private ntfy heartbeat topic:

- Prometheus' always-firing `Watchdog` alert, delivered by Alertmanager
  every 15 minutes (tag `heartbeat`). It arrives only if Prometheus,
  Alertmanager, the host and its network all work.
- `sleep-announcer` (a user service on the host) publishes tag `suspend`
  just before the host sleeps and `resume` when it wakes. The host suspends
  most nights, and that is not an outage (error budget policy), so a host
  that said it was going to sleep is not paged for.

Decision, from the newest message in the topic's 12-hour cache:

- `suspend`: asleep, no page.
- anything else, at most GRACE_MINUTES old: alive.
- anything else, older: page "no heartbeat".
- nothing cached: keep "asleep" if that was the last state. After any
  other state, page: silent for 12 hours without saying it would sleep.

It pages once on entering the alert state, every REPEAT_HOURS while it
lasts, and sends a "resolved" message when heartbeats return. State is
carried between runs in a small JSON file (Actions cache).

Environment: KIF_HEARTBEAT_URL and KIF_PAGE_URL (https://ntfy.sh/<topic>;
repository secrets), STATE_FILE, GRACE_MINUTES (45), REPEAT_HOURS (4).
Exit status 1 when ntfy cannot be read, so the run fails and GitHub emails
the owner: a second, independent channel.
"""

import json
import os
import sys
import time
import urllib.request

CACHE_HOURS = 12


def classify(message):
    tags = message.get("tags") or []
    return "suspend" if "suspend" in tags else "alive"


def decide(now, messages, state, grace, repeat):
    """Return (new_state, notification or None). Pure: no I/O.

    messages: ntfy message dicts with "time" (unix seconds) and "tags".
    state: {"status": "ok"|"alert"|"asleep"|"unknown", "last_page": float}.
    notification: {"kind": "page"|"resolved", "text": str}.
    """
    prev = state.get("status", "unknown")
    last_page = float(state.get("last_page", 0))
    newest = max(messages, key=lambda m: m["time"]) if messages else None

    if newest is not None:
        kind = classify(newest)
        age = now - newest["time"]
        if kind == "suspend":
            status, reason = "asleep", f"host announced suspend {age / 60:.0f} min ago"
        elif age <= grace:
            status, reason = "ok", f"heartbeat {age / 60:.0f} min ago"
        else:
            status, reason = "alert", f"no heartbeat for {age / 60:.0f} min (grace {grace / 60:.0f})"
    elif prev == "asleep":
        status, reason = "asleep", f"no messages in {CACHE_HOURS} h; last state asleep"
    elif prev in ("ok", "alert"):
        status, reason = "alert", f"no heartbeat for over {CACHE_HOURS} h, and no suspend announced"
    else:
        status, reason = "unknown", f"no messages in {CACHE_HOURS} h and no previous state"

    new = {"status": status, "reason": reason, "checked": now, "last_page": last_page}
    note = None
    if status == "alert" and (prev != "alert" or now - last_page >= repeat):
        note = {"kind": "page", "text": f"KIF lab alerting is silent: {reason}. "
                "Prometheus, Alertmanager, the host or its network is down."}
        new["last_page"] = now
    elif prev == "alert" and status in ("ok", "asleep"):
        note = {"kind": "resolved", "text": f"KIF lab alerting is back: {reason}."}
    return new, note


def fetch(url):
    with urllib.request.urlopen(f"{url}/json?poll=1&since={CACHE_HOURS}h", timeout=30) as resp:
        lines = resp.read().decode().splitlines()
    return [m for m in map(json.loads, filter(None, lines)) if m.get("event") == "message"]


def send(url, note):
    page = note["kind"] == "page"
    req = urllib.request.Request(url, data=note["text"].encode(), method="POST", headers={
        "Title": "Dead man's switch" + ("" if page else ": resolved"),
        "Priority": "urgent" if page else "default",
        "Tags": "skull" if page else "white_check_mark",
    })
    urllib.request.urlopen(req, timeout=30).close()


def main():
    heartbeat = os.environ.get("KIF_HEARTBEAT_URL", "")
    page = os.environ.get("KIF_PAGE_URL", "")
    if not (heartbeat and page):
        # Until the owner sets both secrets, warn instead of failing every
        # 10 minutes: a red run each time would only train people to ignore it.
        print("::warning::dead man's switch not configured: set the "
              "KIF_HEARTBEAT_URL and KIF_PAGE_URL repository secrets")
        return 0
    path = os.environ.get("STATE_FILE", ".dms-state.json")
    grace = float(os.environ.get("GRACE_MINUTES", "45")) * 60
    repeat = float(os.environ.get("REPEAT_HOURS", "4")) * 3600
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {}
    try:
        messages = fetch(heartbeat)
    except OSError as err:
        print(f"cannot read the heartbeat topic: {err}", file=sys.stderr)
        return 1
    new, note = decide(time.time(), messages, state, grace, repeat)
    if note:
        send(page, note)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(new, handle)
    print(f"{new['status']}: {new['reason']}" + (f"; sent {note['kind']}" if note else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
