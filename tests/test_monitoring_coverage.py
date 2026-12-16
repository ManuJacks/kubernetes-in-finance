"""Monitoring coverage inventory (CHG-2026-12-16-monitoring-coverage).

monitoring/prometheus/coverage.yml names every source of a metric the rules
read, and the alert that fires when that source goes quiet. These tests keep
it true: a new scrape job, textfile writer or metric family must be added to
the inventory with a watcher, and a watcher must really watch its source.

What a watcher fires on is tested by promtool (coverage.test.yml and the
rule tests); these tests check the shape of what it watches.
"""

import glob
import os
import re

import pytest
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PROM = os.path.join(ROOT, "monitoring", "prometheus")

# Identifiers in an expression that are not metric names.
KEYWORDS = {"and", "or", "unless", "by", "without", "on", "ignoring", "group_left", "group_right", "bool", "offset", "inf", "nan"}


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def inventory():
    return yaml.safe_load(read("monitoring", "prometheus", "coverage.yml"))


def rules():
    out = []
    for path in sorted(glob.glob(os.path.join(PROM, "rules", "*.yml"))):
        for group in yaml.safe_load(read(path))["groups"]:
            out.extend(group["rules"])
    return out


def alerts():
    return {r["alert"]: r for r in rules() if "alert" in r}


def recordings():
    return {r["record"]: r for r in rules() if "record" in r}


def squash(expr):
    return re.sub(r"\s+", "", expr)


def metric_names(expr):
    """Metric names an expression selects (recording rule names excluded)."""
    text = re.sub(r'"(?:[^"\\]|\\.)*"', '""', expr)                      # strings
    text = re.sub(r"\{[^}]*\}", "", text)                                # label matchers
    text = re.sub(r"\[[^\]]*\]", "", text)                               # ranges
    text = re.sub(r"\b(by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", "", text)
    names = set()
    for match in re.finditer(r"(?<![\w.$])([A-Za-z_:][\w:]*)\s*(\()?", text):
        name, call = match.group(1), match.group(2)
        if call or name in KEYWORDS or ":" in name:
            continue
        names.add(name)
    return names


def scrape_jobs_configured():
    config = yaml.safe_load(read("monitoring", "prometheus", "prometheus.yml"))
    return [job["job_name"] for job in config["scrape_configs"]]


def textfile_writers():
    """Scripts that write a *.prom file into the textfile directory."""
    found = set()
    for pattern in ("monitoring/collectors/*", "scripts/*.sh", "scripts/**/*.sh", "scripts/**/*.py"):
        for path in glob.glob(os.path.join(ROOT, pattern), recursive=True):
            if os.path.isfile(path) and re.search(r"\.prom\b", read(path)):
                found.add(os.path.relpath(path, ROOT))
    return found


def ages(expr, heartbeat_name):
    """True if expr reads time() - heartbeat, directly or through a recording rule."""
    direct = re.compile(r"time\(\)\s*-\s*\(?\s*" + re.escape(heartbeat_name) + r"\b")
    if direct.search(expr):
        return True
    return any(name in expr and direct.search(rule["expr"]) for name, rule in recordings().items())


def test_every_scrape_job_is_in_the_inventory():
    listed = [s["job"] for s in inventory()["scrape_jobs"]]
    assert sorted(listed) == sorted(scrape_jobs_configured())
    assert len(listed) == len(set(listed))


def test_every_textfile_writer_is_in_the_inventory():
    listed = {s["writer"] for s in inventory()["textfiles"]}
    assert listed == textfile_writers()


def test_every_drill_script_is_one_source():
    """The drill label in the inventory is the one the script writes."""
    for source in inventory()["textfiles"]:
        if "drill" in source:
            assert f'drill="{source["drill"]}"' in read(source["writer"]), source["writer"]
            assert f'drill="{source["drill"]}"' in source["heartbeat"]


def test_every_source_is_watched_or_unwatched_for_a_reason():
    for source in inventory()["scrape_jobs"] + inventory()["textfiles"]:
        name = source.get("job") or source["writer"]
        assert bool(source.get("watched_by")) != bool(source.get("unwatched")), name
        for alert in source.get("watched_by", []):
            assert alert in alerts(), f"{name}: watcher {alert} is not an alert rule"


def test_unwatched_sources_are_not_read_by_any_rule():
    for source in inventory()["scrape_jobs"]:
        if source.get("unwatched"):
            for rule in rules():
                assert f'job="{source["job"]}"' not in squash(rule["expr"]), (source["job"], rule.get("alert") or rule.get("record"))


def test_every_metric_a_rule_reads_comes_from_a_watched_source():
    inv = inventory()
    watched = [s for s in inv["scrape_jobs"] + inv["textfiles"] if s.get("watched_by")]
    synthetic = set(inv["synthetic"])
    orphans = {}
    for rule in rules():
        for name in metric_names(rule["expr"]):
            if name in synthetic:
                continue
            if not any(name.startswith(prefix) for s in watched for prefix in s["provides"]):
                orphans.setdefault(name, rule.get("alert") or rule.get("record"))
    assert not orphans, f"metrics with no watched source in coverage.yml: {orphans}"


@pytest.mark.parametrize("source", inventory()["scrape_jobs"], ids=lambda s: s["job"])
def test_scrape_job_watcher_reads_the_job(source):
    if source.get("unwatched") or source.get("external"):
        return
    job = source["job"]
    for alert in source["watched_by"]:
        expr = squash(alerts()[alert]["expr"])
        reads_up = f'up{{job="{job}"}}==0' in expr
        reads_absent = re.search(r'absent\(\w+\{[^}]*job="' + re.escape(job) + '"', expr)
        assert reads_up or reads_absent, f"{alert} does not watch job {job}"
        if not source.get("discovered") and reads_up and not reads_absent:
            # A static target always has an up series while Prometheus runs.
            assert job in scrape_jobs_configured()


def test_prometheus_itself_is_watched_from_outside():
    """The always-firing Watchdog goes to the dead man's switch receiver."""
    assert alerts()["Watchdog"]["expr"].strip() == "vector(1)"
    config = yaml.safe_load(read("monitoring", "alertmanager", "alertmanager.yml"))
    routes = config["route"].get("routes", [])
    assert any('alertname="Watchdog"' in m for r in routes for m in r.get("matchers", []))


@pytest.mark.parametrize("source", inventory()["textfiles"], ids=lambda s: s.get("drill") or os.path.basename(s["writer"]))
def test_textfile_watcher_reads_heartbeat_age_and_absence(source):
    heartbeat = source["heartbeat"]
    name = heartbeat.split("{")[0]
    assert name in read(source["writer"]), f"{source['writer']} does not write {name}"
    for alert in source["watched_by"]:
        expr = alerts()[alert]["expr"]
        assert ages(expr, name), f"{alert} does not read the age of {name}"
        assert f"absent({squash(heartbeat)})" in squash(expr), f"{alert}: a {name} never written would not fire it"


def test_metric_name_extraction():
    """The parser the orphan check relies on."""
    expr = ('sum by (instance) (rate(container_cpu_usage_seconds_total{id="/"}[5m])) '
            '/ on (instance) group_left machine_cpu_cores > 0 or absent(up{job="x"}) '
            'unless slo:api:ratio offset 5m')
    assert metric_names(expr) == {"container_cpu_usage_seconds_total", "machine_cpu_cores", "up"}
