"""The external dead man's switch (CHG-2026-12-05-dead-mans-switch)."""

import importlib.util
import os

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
spec = importlib.util.spec_from_file_location(
    "deadman_check", os.path.join(ROOT, "scripts", "alerting", "deadman_check.py")
)
dms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dms)

NOW = 1_800_000_000.0
GRACE = 45 * 60
REPEAT = 4 * 3600


def hb(minutes_ago, tag="heartbeat"):
    return {"time": NOW - minutes_ago * 60, "tags": [tag]}


def run(messages, status=None, last_page=0.0):
    state = {} if status is None else {"status": status, "last_page": last_page}
    return dms.decide(NOW, messages, state, GRACE, REPEAT)


def test_fresh_heartbeat_is_ok_and_quiet():
    state, note = run([hb(30), hb(15)], "ok")
    assert state["status"] == "ok" and note is None


def test_stale_heartbeat_pages_once():
    state, note = run([hb(60)], "ok")
    assert state["status"] == "alert" and note["kind"] == "page"
    again, note = dms.decide(NOW + 600, [hb(70)], state, GRACE, REPEAT)
    assert again["status"] == "alert" and note is None


def test_alert_repeats_after_the_repeat_interval():
    _, note = run([hb(300)], "alert", last_page=NOW - REPEAT)
    assert note["kind"] == "page"


def test_announced_suspend_is_not_paged_even_when_old():
    state, note = run([hb(600), hb(500, "suspend")], "ok")
    assert state["status"] == "asleep" and note is None


def test_long_sleep_past_the_ntfy_cache_stays_asleep():
    state, note = run([], "asleep")
    assert state["status"] == "asleep" and note is None


def test_silence_without_a_suspend_pages():
    """The host reset or died: no suspend was announced."""
    state, note = run([], "ok")
    assert state["status"] == "alert" and note["kind"] == "page"


def test_resume_counts_as_alive():
    state, note = run([hb(400, "suspend"), hb(2, "resume")], "asleep")
    assert state["status"] == "ok" and note is None


def test_recovery_sends_resolved():
    state, note = run([hb(5)], "alert", last_page=NOW - 600)
    assert state["status"] == "ok" and note["kind"] == "resolved"


def test_first_run_without_data_does_not_page():
    state, note = run([], None)
    assert state["status"] == "unknown" and note is None


def test_watchdog_is_routed_to_the_heartbeat_receiver_only():
    with open(os.path.join(ROOT, "monitoring", "alertmanager", "alertmanager.yml"), encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    first = config["route"]["routes"][0]
    assert first["matchers"] == ['alertname="Watchdog"']
    assert first["receiver"] == "heartbeat"
    assert not first.get("continue", False), "the heartbeat must not also reach a person"
    receiver = next(r for r in config["receivers"] if r["name"] == "heartbeat")
    assert receiver["webhook_configs"][0]["url_file"] == "/etc/alertmanager/secrets/heartbeat-url"


def test_heartbeat_rate_stays_well_inside_the_ntfy_free_tier():
    """At most one heartbeat per 15 minutes: 96 a day if awake all day."""
    with open(os.path.join(ROOT, "monitoring", "alertmanager", "alertmanager.yml"), encoding="utf-8") as handle:
        first = yaml.safe_load(handle)["route"]["routes"][0]
    assert first["repeat_interval"] == "15m"
    assert dms.CACHE_HOURS == 12, "ntfy.sh keeps messages 12 hours; the asleep logic relies on it"


def test_unconfigured_switch_warns_instead_of_failing(monkeypatch, capsys):
    monkeypatch.delenv("KIF_HEARTBEAT_URL", raising=False)
    monkeypatch.setenv("KIF_PAGE_URL", "")
    assert dms.main() == 0
    assert "not configured" in capsys.readouterr().out
