#!/usr/bin/env python3
"""Tell the external dead man's switch that the host is going to sleep or
shutting down, and that it woke (CHG-2026-12-05-dead-mans-switch,
CHG-2026-12-07-dead-mans-switch-healthchecks).

The host suspends most nights. Without this, the switch could not tell a
host that went to sleep from one that died, and would page every night.

Two checkers are told:

- the ntfy heartbeat topic read by the GitHub Actions checker: a `suspend`
  or `resume` message;
- healthchecks.io, the primary checker: on sleep the check is paused
  (Management API, read-write key); on wake it is pinged, which un-pauses it
  (the check must keep `manual_resume` off).

Holds a logind "delay" inhibitor lock (no root needed) so the messages are
sent before the host sleeps, then releases it. logind waits at most
InhibitDelayMaxSec (5 s by default), so the requests run in parallel with a
4 s timeout. On wake there is no such limit and the network may still be
coming up, so the wake messages are retried for about two minutes.

    sleep-announcer.py NTFY_URL_FILE [HC_PING_URL_FILE HC_API_KEY_FILE]

Without the healthchecks.io files only ntfy is told. Secrets are read from
the files on every event and never printed.
"""

import os
import re
import sys
import threading
import time
import urllib.request

HC_API = "https://healthchecks.io/api/v3/checks"
HC_PING = re.compile(r"^https://hc-ping\.com/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$")
TIMEOUT = 4
WAKE_ATTEMPTS = 12
WAKE_RETRY_SECONDS = 10
WHAT = "sleep:shutdown"


def hc_check_uuid(ping_url):
    """The check's UUID, from a ping URL of the form https://hc-ping.com/<uuid>."""
    match = HC_PING.match(ping_url)
    if not match:
        raise ValueError("the healthchecks.io ping URL must be https://hc-ping.com/<uuid>")
    return match.group(1)


def requests_for(tag, text, ntfy_url, hc_ping_url=None, hc_api_key=None):
    """(name, Request) pairs announcing `tag` ("suspend" or "resume")."""
    pairs = [
        (
            "ntfy",
            urllib.request.Request(
                ntfy_url, data=text.encode(), method="POST", headers={"Tags": tag, "Title": f"kif host {tag}"}
            ),
        )
    ]
    if hc_ping_url:
        uuid = hc_check_uuid(hc_ping_url)
        if tag == "suspend":
            pairs.append(
                (
                    "healthchecks pause",
                    urllib.request.Request(
                        f"{HC_API}/{uuid}/pause", data=b"", method="POST", headers={"X-Api-Key": hc_api_key}
                    ),
                )
            )
        else:
            pairs.append(("healthchecks ping", urllib.request.Request(hc_ping_url, method="GET")))
    return pairs


def send_all(pairs, opener=urllib.request.urlopen):
    """Send every request in parallel; return {name: "ok" or "failed: ..."}."""
    results = {}

    def one(name, request):
        try:
            opener(request, timeout=TIMEOUT).close()
            results[name] = "ok"
        except (OSError, ValueError) as err:  # URLError and HTTPError are OSErrors
            results[name] = f"failed: {err}"

    threads = [threading.Thread(target=one, args=pair, daemon=True) for pair in pairs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(TIMEOUT + 0.5)
    for name, _ in pairs:
        results.setdefault(name, "failed: timed out")
    return results


def read_config(argv):
    def read(path):
        with open(path, encoding="utf-8") as handle:
            return handle.read().strip()

    ntfy = read(argv[1])
    if len(argv) >= 4:
        return ntfy, read(argv[2]), read(argv[3])
    return ntfy, None, None


def redact(message, secrets):
    """The message with every secret value (and any part of it) replaced.
    urllib puts a malformed URL in its error text, so a broken secret file
    would otherwise reach the journal."""
    for secret in secrets:
        for part in {secret, *secret.replace("://", "/").split("/")}:
            if len(part) >= 8:
                message = message.replace(part, "<redacted>")
    return message


def announce(tag, text, argv, attempts=1, retry_seconds=0.0, opener=urllib.request.urlopen, sleep=time.sleep):
    """Announce to every checker; retry the ones that failed. Returns the results."""
    secrets = []
    try:
        config = read_config(argv)
        secrets = [value for value in config if value]
        pairs = requests_for(tag, text, *config)
    except (OSError, ValueError) as err:
        print(redact(f"announcing {tag} failed: {err}", secrets), file=sys.stderr, flush=True)
        return {}
    results = {}
    for attempt in range(attempts):
        if attempt:
            sleep(retry_seconds)
        pending = [pair for pair in pairs if results.get(pair[0]) != "ok"]
        results.update(send_all(pending, opener))
        if all(value == "ok" for value in results.values()):
            break
    for name, value in results.items():
        stream = sys.stdout if value == "ok" else sys.stderr
        results[name] = value = redact(value, secrets)
        print(f"{tag} -> {name}: {value}", file=stream, flush=True)
    return results


def main():
    import dbus  # pylint: disable=import-outside-toplevel
    from dbus.mainloop.glib import DBusGMainLoop  # pylint: disable=import-outside-toplevel
    from gi.repository import GLib  # pylint: disable=import-outside-toplevel

    argv = sys.argv
    DBusGMainLoop(set_as_default=True)
    bus = dbus.SystemBus()
    manager = dbus.Interface(
        bus.get_object("org.freedesktop.login1", "/org/freedesktop/login1"),
        "org.freedesktop.login1.Manager",
    )
    lock = {"fd": None}

    def take():
        if lock["fd"] is None:
            lock["fd"] = manager.Inhibit(WHAT, "kif-sleep-announcer", "Tell the dead man's switch first", "delay")

    def release():
        if lock["fd"] is not None:
            os.close(lock["fd"].take())
            lock["fd"] = None

    def wake(text):
        # Off the D-Bus thread: the network may need a while after resume.
        threading.Thread(
            target=announce,
            args=("resume", text, argv),
            kwargs={"attempts": WAKE_ATTEMPTS, "retry_seconds": WAKE_RETRY_SECONDS},
            daemon=True,
        ).start()

    def on_sleep(going):
        if going:
            announce("suspend", "host going to sleep", argv)
            release()
        else:
            wake("host woke up")
            take()

    def on_shutdown(going):
        if going:
            announce("suspend", "host shutting down", argv)
            release()

    bus.add_signal_receiver(on_sleep, "PrepareForSleep", "org.freedesktop.login1.Manager", "org.freedesktop.login1")
    bus.add_signal_receiver(on_shutdown, "PrepareForShutdown", "org.freedesktop.login1.Manager", "org.freedesktop.login1")
    take()
    wake("announcer started")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
