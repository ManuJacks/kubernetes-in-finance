"""CHG-2026-12-07-overdue-detection-actions: static guards.

The alert behaviour itself is tested by promtool
(monitoring/prometheus/tests/detection-actions.test.yml); these keep the
pieces around it in step.
"""

import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MON = os.path.join(ROOT, "monitoring")
ROLES = os.path.join(ROOT, "ansible", "roles")


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


def scrape_job(name):
    config = yaml.safe_load(read("monitoring", "prometheus", "prometheus.yml"))
    return next(job for job in config["scrape_configs"] if job["job_name"] == name)


def inventory_groups():
    inv = yaml.safe_load(read("ansible", "inventory", "hosts.example.yml"))["all"]["children"]
    return {name: set((group or {}).get("hosts") or {}) for name, group in inv.items()}


def test_cluster_nodes_scrape_matches_the_playbook_hosts():
    """The playbook installs node-exporter where Prometheus scrapes it, and nowhere else.

    A node scraped but not installed raises ClusterNodeExporterDown forever;
    a node installed but not scraped gives the false comfort of a metric
    nobody reads.
    """
    plays = yaml.safe_load(read("ansible", "playbooks", "20-node-exporter.yml"))
    hosts = {h.strip() for h in plays[0]["hosts"].split(",")}
    groups = inventory_groups()
    installed = set().union(*(groups[h] for h in hosts))
    scraped = {t["labels"]["node"] for t in scrape_job("cluster-nodes")["static_configs"]}
    assert scraped == installed


def test_cluster_nodes_stay_off_the_api_path_during_the_freeze():
    """Control-plane VMs are on the API path (error budget policy)."""
    scraped = {t["labels"]["node"] for t in scrape_job("cluster-nodes")["static_configs"]}
    assert not scraped & inventory_groups()["control_plane"]


def test_node_exporter_is_verified_and_not_on_every_interface():
    defaults = yaml.safe_load(read("ansible", "roles", "node-exporter", "defaults", "main.yml"))
    assert defaults["node_exporter_checksum"].startswith("sha256:")
    assert "0.0.0.0" not in defaults["node_exporter_listen_address"]
    assert defaults["node_exporter_listen_address"].startswith("{{ ansible_host }}")
    unit = read("ansible", "roles", "node-exporter", "templates", "node-exporter.service.j2")
    assert "MemoryMax=" in unit and "User=node-exporter" in unit


def test_host_unit_collector_runs_every_30_seconds_on_multipassd():
    timer = read("ansible", "roles", "monitoring", "templates", "kif-host-units.timer.j2")
    assert re.search(r"^OnUnitActiveSec=30s$", timer, re.M)
    service = read("ansible", "roles", "monitoring", "templates", "kif-host-units.service.j2")
    assert "config/collectors/host-units-metrics.sh" in service
    script = os.path.join(MON, "collectors", "host-units-metrics.sh")
    assert os.access(script, os.X_OK)
    assert "snap.multipass.multipassd.service" in read("monitoring", "collectors", "host-units-metrics.sh")
    tasks = yaml.safe_load(read("ansible", "roles", "monitoring", "tasks", "main.yml"))
    enabled = [t for t in tasks if t.get("ansible.builtin.systemd_service", {}).get("name") == "kif-host-units.timer"]
    assert enabled and enabled[0]["ansible.builtin.systemd_service"]["enabled"] is True


def test_symptom_tickets_wait_for_the_settling_period():
    """Every alert the node-loss inhibit hides also waits 15 minutes after recovery."""
    am = yaml.safe_load(read("monitoring", "alertmanager", "alertmanager.yml"))
    rule = next(r for r in am["inhibit_rules"] if r["source_matchers"] == ['alertname="KubeNodeNotReady"'])
    targets = set(re.search(r'=~"([^"]+)"', rule["target_matchers"][0]).group(1).split("|"))
    workloads = yaml.safe_load(read("monitoring", "prometheus", "rules", "kubernetes-workloads.yml"))
    exprs = {r["alert"]: r["expr"] for g in workloads["groups"] for r in g["rules"] if "alert" in r}
    for name in targets & set(exprs):
        assert "unless on () cluster:nodes_not_ready_within_15m:count" in exprs[name], name
    assert targets - set(exprs) == {"ClusterNodeExporterDown"}


def test_ci_runs_every_promtool_test_file():
    ci = read(".github", "workflows", "ci.yml")
    for name in os.listdir(os.path.join(MON, "prometheus", "tests")):
        if name.endswith(".test.yml"):
            assert f"/etc/prometheus/tests/{name}" in ci, f"{name} is not run in CI"
