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
    files = [w["url_file"] for w in receiver["webhook_configs"]]
    # ntfy for the GitHub Actions backstop, healthchecks.io as the primary checker.
    assert files == ["/etc/alertmanager/secrets/heartbeat-url", "/etc/alertmanager/secrets/healthchecks-ping-url"]
    assert not any(w.get("send_resolved") for w in receiver["webhook_configs"])


def test_alertmanager_gets_the_ping_url_and_the_announcer_gets_both_files():
    role = os.path.join(ROOT, "ansible", "roles", "monitoring")
    with open(os.path.join(role, "templates", "docker-compose.yml.j2"), encoding="utf-8") as handle:
        assert "secrets/healthchecks-ping-url:/etc/alertmanager/secrets/healthchecks-ping-url:ro" in handle.read()
    with open(os.path.join(role, "templates", "kif-sleep-announcer.service.j2"), encoding="utf-8") as handle:
        unit = handle.read()
    assert "secrets/heartbeat-topic-url" in unit
    assert "secrets/healthchecks-ping-url" in unit and "secrets/healthchecks-api-key" in unit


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


# --- The sleep announcer (CHG-2026-12-07-dead-mans-switch-healthchecks) -----
ann_spec = importlib.util.spec_from_file_location(
    "sleep_announcer", os.path.join(ROOT, "monitoring", "heartbeat", "sleep-announcer.py")
)
ann = importlib.util.module_from_spec(ann_spec)
ann_spec.loader.exec_module(ann)  # imports no D-Bus at module level

CHECK = "0b5a1c2d-3e4f-4a5b-8c6d-7e8f9a0b1c2d"
PING = f"https://hc-ping.com/{CHECK}"
NTFY = "https://ntfy.example.invalid/kif-hb-test"
KEY = "-".join(["fake", "hc", "key"])


class FakeOpener:
    """Records requests; fails the ones whose name is in `failing` (by URL)."""

    def __init__(self, failing=()):
        self.calls = []
        self.failing = list(failing)

    def __call__(self, request, timeout):
        self.calls.append((request.get_method(), request.full_url, dict(request.header_items())))
        if any(part in request.full_url for part in self.failing):
            raise OSError("network is unreachable")

        class Response:
            def close(self):
                pass

        return Response()


def config_files(tmp_path, with_hc=True):
    paths = [tmp_path / "ntfy", tmp_path / "ping", tmp_path / "key"]
    for path, value in zip(paths, (NTFY, PING, KEY)):
        path.write_text(value + "\n")
    return ["sleep-announcer.py"] + [str(p) for p in (paths if with_hc else paths[:1])]


def test_ping_url_must_be_the_uuid_form():
    assert ann.hc_check_uuid(PING) == CHECK
    for bad in ("https://hc-ping.com/pingkey/my-slug", "http://hc-ping.com/" + CHECK, PING + "/fail"):
        try:
            ann.hc_check_uuid(bad)
        except ValueError as err:
            assert bad not in str(err), "the URL works like a credential: never in a message"
        else:
            raise AssertionError(bad)


def test_suspend_pauses_the_check_and_tells_ntfy(tmp_path):
    opener = FakeOpener()
    results = ann.announce("suspend", "host going to sleep", config_files(tmp_path), opener=opener)
    assert results == {"ntfy": "ok", "healthchecks pause": "ok"}
    calls = {url: (method, headers) for method, url, headers in opener.calls}
    assert calls[f"https://healthchecks.io/api/v3/checks/{CHECK}/pause"][0] == "POST"
    assert calls[f"https://healthchecks.io/api/v3/checks/{CHECK}/pause"][1]["X-api-key"] == KEY
    assert calls[NTFY][0] == "POST" and calls[NTFY][1]["Tags"] == "suspend"
    assert PING not in calls, "a ping would un-pause the check"


def test_wake_pings_the_check_without_the_api_key(tmp_path):
    opener = FakeOpener()
    results = ann.announce("resume", "host woke up", config_files(tmp_path), opener=opener)
    assert results == {"ntfy": "ok", "healthchecks ping": "ok"}
    [ping] = [c for c in opener.calls if c[1] == PING]
    assert ping[0] == "GET" and "X-api-key" not in ping[2]


def test_wake_retries_only_what_failed_until_the_network_is_up(tmp_path, capsys):
    opener = FakeOpener(failing=["hc-ping.com"])
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 2:
            opener.failing.clear()  # the network came up

    results = ann.announce("resume", "host woke up", config_files(tmp_path), attempts=12, retry_seconds=10, opener=opener, sleep=sleep)
    assert results == {"ntfy": "ok", "healthchecks ping": "ok"}
    assert sleeps == [10, 10]
    assert sum(1 for c in opener.calls if c[1] == NTFY) == 1, "ntfy succeeded first time; not resent"
    assert sum(1 for c in opener.calls if c[1] == PING) == 3


def test_a_failure_is_logged_without_secrets(tmp_path, capsys):
    opener = FakeOpener(failing=["healthchecks.io"])
    results = ann.announce("suspend", "host going to sleep", config_files(tmp_path), opener=opener)
    assert results["healthchecks pause"].startswith("failed:") and results["ntfy"] == "ok"
    err = capsys.readouterr().err
    assert "healthchecks pause: failed" in err
    assert KEY not in err and CHECK not in err and NTFY not in err


def test_a_malformed_secret_file_is_never_echoed(tmp_path, capsys):
    """urllib's error text contains the URL: a broken file must not reach the journal."""
    bad = tmp_path / "ntfy"
    bad.write_text("kif-notaurl0123456789\n")
    assert ann.announce("suspend", "host going to sleep", ["sleep-announcer.py", str(bad)]) == {}
    err = capsys.readouterr().err
    assert "announcing suspend failed" in err and "kif-notaurl0123456789" not in err


def test_a_failure_message_containing_the_url_is_redacted(tmp_path, capsys):
    class Leaky(FakeOpener):
        def __call__(self, request, timeout):
            raise ValueError(f"URL can't contain control characters. {request.full_url!r}")

    results = ann.announce("resume", "host woke up", config_files(tmp_path), opener=Leaky())
    out = capsys.readouterr()
    for text in [out.err, out.out, *results.values()]:
        assert NTFY not in text and PING not in text and CHECK not in text and "kif-" not in text.replace("kif host", "")


def test_without_healthchecks_files_only_ntfy_is_told(tmp_path):
    opener = FakeOpener()
    assert ann.announce("suspend", "host going to sleep", config_files(tmp_path, with_hc=False), opener=opener) == {"ntfy": "ok"}


def test_a_hung_request_cannot_hold_the_sleep_lock_past_logind(tmp_path):
    """logind waits at most 5 s (InhibitDelayMaxSec) for the delay lock."""
    assert ann.TIMEOUT + 0.5 < 5
