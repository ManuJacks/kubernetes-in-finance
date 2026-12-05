#!/usr/bin/env python3
"""Tell the external dead man's switch that the host is going to sleep or
shutting down, and that it woke (CHG-2026-12-05-dead-mans-switch).

The host suspends most nights. Without this, the switch could not tell a
host that went to sleep from one that died, and would page every night.

Holds a logind "delay" inhibitor lock (no root needed) so the message is
sent before the host sleeps, then releases it. logind waits at most
InhibitDelayMaxSec (5 s by default); the publish times out at 4 s.

    sleep-announcer.py <file holding https://ntfy.sh/<heartbeat topic>>
"""

import os
import sys
import urllib.request

import dbus
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib

URL_FILE = sys.argv[1]
WHAT = "sleep:shutdown"


def publish(tag, text):
    try:
        with open(URL_FILE, encoding="utf-8") as handle:
            url = handle.read().strip()
        request = urllib.request.Request(
            url, data=text.encode(), method="POST", headers={"Tags": tag, "Title": f"kif host {tag}"}
        )
        urllib.request.urlopen(request, timeout=4).close()
        print(f"published {tag}", flush=True)
    except OSError as err:
        print(f"publishing {tag} failed: {err}", file=sys.stderr, flush=True)


def main():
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

    def on_sleep(going):
        if going:
            publish("suspend", "host going to sleep")
            release()
        else:
            publish("resume", "host woke up")
            take()

    def on_shutdown(going):
        if going:
            publish("suspend", "host shutting down")
            release()

    bus.add_signal_receiver(on_sleep, "PrepareForSleep", "org.freedesktop.login1.Manager", "org.freedesktop.login1")
    bus.add_signal_receiver(on_shutdown, "PrepareForShutdown", "org.freedesktop.login1.Manager", "org.freedesktop.login1")
    take()
    publish("resume", "announcer started")
    GLib.MainLoop().run()


if __name__ == "__main__":
    main()
