"""PRB-2026-12-14-prometheus-size-retention: Prometheus keeps the history the
SLO needs.

The 1GB size cap of 2026-11-21 held about 7 days at the 2026-12-14 rate and
deleted the error budget's history without an alert. Time must be the
binding limit; the size cap only guards the disk.
"""

import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Measured 2026-12-14: blocks + WAL + head chunks grew about 115 MB a day.
MEASURED_BYTES_PER_DAY = 115e6
HEADROOM = 2
UNITS = {"KB": 1e3, "MB": 1e6, "GB": 1e9, "TB": 1e12, "KiB": 2**10, "MiB": 2**20, "GiB": 2**30, "B": 1}


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


def defaults():
    return yaml.safe_load(read("ansible", "roles", "monitoring", "defaults", "main.yml"))


def size_bytes(text):
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(KiB|MiB|GiB|KB|MB|GB|TB|B)", text)
    assert m, f"unparsed size {text!r}"
    return float(m.group(1)) * UNITS[m.group(2)]


def days(text):
    m = re.fullmatch(r"(\d+)d", text)
    assert m, f"retention time {text!r} should be in days"
    return int(m.group(1))


def slo_window_days():
    rules = read("monitoring", "prometheus", "rules", "api-availability-slo.yml")
    return max(int(d) for d in re.findall(r"\[(\d+)d\]", rules))


def test_retention_time_covers_the_slo_window():
    assert days(defaults()["monitoring_retention_time"]) >= slo_window_days()


def test_size_cap_does_not_cut_the_retention_time_short():
    d = defaults()
    need = days(d["monitoring_retention_time"]) * MEASURED_BYTES_PER_DAY * HEADROOM
    assert size_bytes(d["monitoring_retention_size"]) >= need


def test_both_limits_reach_prometheus():
    compose = read("ansible", "roles", "monitoring", "templates", "docker-compose.yml.j2")
    assert "--storage.tsdb.retention.time={{ monitoring_retention_time }}" in compose
    assert "--storage.tsdb.retention.size={{ monitoring_retention_size }}" in compose


def test_deletion_by_size_is_alerted():
    rules = yaml.safe_load(read("monitoring", "prometheus", "rules", "prometheus-storage.yml"))
    exprs = {r["alert"]: r["expr"] for g in rules["groups"] for r in g["rules"] if "alert" in r}
    assert "prometheus_tsdb_size_retentions_total" in exprs["PrometheusDataDeletedBySize"]
    assert "ratio_of_size_cap" in exprs["PrometheusStorageNearSizeCap"]
