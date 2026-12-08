"""Prometheus reads the cluster with its own least-privilege identity
(CHG-2026-12-07-prometheus-scrape-identity), and no credential reaches the
playbook output."""

import os

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROLE = os.path.join(ROOT, "ansible", "roles", "monitoring")
PROM = os.path.join(ROOT, "monitoring", "prometheus", "prometheus.yml")
SCRAPER = os.path.join(ROLE, "files", "prometheus-scraper.yaml")
API = "10.97.3.100:6443"
TOKEN = "/etc/prometheus-secrets/kubernetes-token"


def load(path):
    with open(path) as f:
        return f.read()


def tasks():
    return yaml.safe_load(load(os.path.join(ROLE, "tasks", "main.yml")))


def cluster_jobs():
    """Jobs that read through the API server. Blackbox probes of /readyz
    (job api-vip) go through the blackbox exporter, anonymously."""
    cfg = yaml.safe_load(load(PROM))
    return [
        job for job in cfg["scrape_configs"]
        if job.get("metrics_path") != "/probe" and API in yaml.safe_dump(job)
    ]


def test_no_client_certificate_anywhere_in_prometheus_config():
    text = load(PROM)
    assert "cert_file" not in text
    assert "key_file" not in text
    assert "kubernetes-client" not in text


def test_every_cluster_job_and_discovery_uses_the_token():
    jobs = cluster_jobs()
    assert {j["job_name"] for j in jobs} >= {"kubernetes-cadvisor", "kube-state-metrics", "production-debug-mcp"}
    for job in jobs:
        assert job["authorization"] == {"credentials_file": TOKEN}, job["job_name"]
        for sd in job.get("kubernetes_sd_configs", []):
            assert sd["authorization"] == {"credentials_file": TOKEN}, job["job_name"]


def test_role_never_handles_admin_client_credentials():
    text = load(os.path.join(ROLE, "tasks", "main.yml"))
    assert "client-key-data" not in text
    assert "client-certificate-data" not in text


def test_tasks_that_touch_secrets_set_no_log():
    """Any task that reads the kubeconfig or the token must not print it.
    The CA task is the one exception: it extracts only the public CA."""
    for task in tasks():
        body = yaml.safe_dump(task)
        if task["name"].startswith("Install the cluster CA"):
            assert "client-" not in body
            continue
        if "monitoring_scrape_token" in body or "slurp" in body or "kubernetes-token" in body:
            assert task.get("no_log") is True, task["name"]


def test_old_admin_key_files_are_removed_from_the_host():
    removal = [t for t in tasks() if t["name"].startswith("Remove the admin client certificate")]
    assert len(removal) == 1
    assert removal[0]["ansible.builtin.file"]["state"] == "absent"
    assert set(removal[0]["loop"]) == {"kubernetes-client.crt", "kubernetes-client.key"}


def test_token_is_mounted_read_only_into_prometheus_only():
    compose = load(os.path.join(ROLE, "templates", "docker-compose.yml.j2"))
    mounts = [line for line in compose.splitlines() if "prometheus-kubernetes-token" in line]
    assert mounts == [
        "      - {{ monitoring_home }}/secrets/prometheus-kubernetes-token:" + TOKEN + ":ro"
    ]
    prometheus_block = compose.split("\n  prometheus:\n")[1].split("\n  blackbox:\n")[0]
    assert "prometheus-kubernetes-token" in prometheus_block


def docs():
    return [d for d in yaml.safe_load_all(load(SCRAPER)) if d]


def test_scraper_identity_is_least_privilege():
    rules = {}
    for doc in docs():
        if doc["kind"] in ("ClusterRole", "Role"):
            ns = doc["metadata"].get("namespace", "cluster")
            for rule in doc["rules"]:
                assert "*" not in rule["verbs"] and "*" not in rule["resources"], rule
                assert not set(rule["verbs"]) & {"create", "update", "patch", "delete", "deletecollection",
                                                 "impersonate", "escalate", "bind"}, rule
                for res in rule["resources"]:
                    rules.setdefault((ns, res), set()).update(rule["verbs"])
    assert rules == {
        ("cluster", "nodes/proxy"): {"get"},
        ("kube-system", "services/proxy"): {"get"},
        ("debug-system", "pods"): {"get", "list", "watch"},
        ("debug-system", "pods/proxy"): {"get"},
    }
    ksm = [d for d in docs() if d["kind"] == "Role" and d["metadata"]["namespace"] == "kube-system"][0]
    assert ksm["rules"][0]["resourceNames"] == ["kube-state-metrics", "kube-state-metrics:http"]


def test_bindings_grant_only_the_scraper_roles_to_the_scraper():
    for doc in docs():
        if doc["kind"] in ("ClusterRoleBinding", "RoleBinding"):
            assert doc["roleRef"]["name"] == "kif:prometheus-scraper"
            assert doc["subjects"] == [
                {"kind": "ServiceAccount", "name": "prometheus-scraper", "namespace": "kif-monitoring"}
            ]


def test_service_account_token_is_not_mounted_into_pods():
    sa = [d for d in docs() if d["kind"] == "ServiceAccount"][0]
    assert sa["automountServiceAccountToken"] is False
