"""Network policy (ADR-008): default deny everywhere but kube-system, and every
allow is narrow. Static checks; the live proof is
scripts/drills/compromised-workload.sh."""

import glob
import os

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
NP = os.path.join(ROOT, "kubernetes", "network-policy")
TENANTS = sorted(glob.glob(os.path.join(ROOT, "kubernetes", "tenants", "app-team-*.yaml")))
CILIUM_KINDS = ("CiliumNetworkPolicy", "CiliumClusterwideNetworkPolicy")


def docs(path):
    with open(path) as fh:
        return [d for d in yaml.safe_load_all(fh) if d]


def policies():
    files = glob.glob(os.path.join(NP, "*.yaml")) + TENANTS
    return [d for f in files for d in docs(f) if d.get("kind") in CILIUM_KINDS]


def vault_ip():
    with open(os.path.join(ROOT, "ansible", "roles", "vault-server", "defaults", "main.yml")) as fh:
        return yaml.safe_load(fh)["vault_listen_ip"]


def test_kustomization_lists_every_policy_file():
    listed = docs(os.path.join(NP, "kustomization.yaml"))[0]["resources"]
    files = sorted(os.path.basename(p) for p in glob.glob(os.path.join(NP, "*.yaml")) if not p.endswith("kustomization.yaml"))
    assert sorted(listed) == files


def test_baseline_denies_everything_but_dns_outside_kube_system():
    (base,) = [p for p in policies() if p["kind"] == "CiliumClusterwideNetworkPolicy"]
    spec = base["spec"]
    assert spec["enableDefaultDeny"] == {"ingress": True, "egress": True}
    assert spec["endpointSelector"] == {"matchExpressions": [
        {"key": "k8s:io.kubernetes.pod.namespace", "operator": "NotIn", "values": ["kube-system"]}]}
    assert "ingress" not in spec
    (rule,) = spec["egress"]
    assert rule["toEndpoints"] == [{"matchLabels": {"k8s:io.kubernetes.pod.namespace": "kube-system", "k8s:k8s-app": "kube-dns"}}]
    ports = {(p["port"], p["protocol"]) for p in rule["toPorts"][0]["ports"]}
    assert ports == {("53", "UDP"), ("53", "TCP")}


# The one documented exception (ADR-008, CHG-2026-12-05-production-debug-slo):
# the API server's pod-proxy traffic reaches pods from the control planes'
# Cilium router addresses, which Cilium identifies as remote-node. That
# policy may use remote-node inbound, to one pod's metrics port only.
REMOTE_NODE_EXCEPTION = ("debug-system", "production-debug-mcp-metrics-from-api")


def test_no_policy_opens_a_broad_path():
    broad_entities = {"world", "all", "cluster", "host", "remote-node"}
    for p in policies():
        name = (p["metadata"].get("namespace"), p["metadata"]["name"])
        for direction in ("ingress", "egress"):
            for rule in p["spec"].get(direction, []):
                ents = set(rule.get("toEntities", []) + rule.get("fromEntities", []))
                allowed = {"remote-node"} if name == REMOTE_NODE_EXCEPTION and direction == "ingress" else set()
                assert not ents & (broad_entities - allowed), f"{p['metadata']['name']}: broad entity {ents & broad_entities}"
                if ents & allowed:
                    assert rule["toPorts"] == [{"ports": [{"port": "9464", "protocol": "TCP"}]}], "remote-node only to the metrics port"
                for cidr in rule.get("toCIDR", []) + rule.get("fromCIDR", []):
                    assert cidr.endswith("/32"), f"{p['metadata']['name']}: CIDR {cidr} wider than one host"
                assert "toCIDRSet" not in rule and "fromCIDRSet" not in rule
                if "toEntities" in rule or "toCIDR" in rule:
                    assert rule.get("toPorts"), f"{p['metadata']['name']}: entity or CIDR allow without a port"


def tenant_request(ns):
    with open(os.path.join(ROOT, "kubernetes", "tenants", "requests", f"{ns[len('app-'):]}.yaml")) as fh:
        return yaml.safe_load(fh)


def test_every_tenant_reaches_only_its_own_namespace():
    for path in TENANTS:
        ns = [d for d in docs(path) if d["kind"] == "Namespace"][0]["metadata"]["name"]
        pols = {d["metadata"]["name"]: d for d in docs(path) if d.get("kind") == "CiliumNetworkPolicy"}
        expected = {"tenant-same-namespace"} | ({"tenant-to-vault"} if tenant_request(ns)["vault"] else set())
        assert set(pols) == expected, path
        assert all(p["metadata"]["namespace"] == ns for p in pols.values())
        spec = pols["tenant-same-namespace"]["spec"]
        assert spec["endpointSelector"] == {}
        assert spec["ingress"] == [{"fromEndpoints": [{}]}]
        assert spec["egress"] == [{"toEndpoints": [{}]}]


def test_tenant_vault_egress_is_opt_in_and_one_host():
    """Only labelled Vault clients in a tenant that asked for Vault reach it."""
    for path in TENANTS:
        for p in docs(path):
            if p.get("kind") != "CiliumNetworkPolicy" or p["metadata"]["name"] != "tenant-to-vault":
                continue
            spec = p["spec"]
            assert spec["endpointSelector"] == {"matchLabels": {"kif.io/vault-client": "true"}}
            assert "ingress" not in spec
            (rule,) = spec["egress"]
            assert rule["toCIDR"] == [f"{vault_ip()}/32"]
            assert rule["toPorts"] == [{"ports": [{"port": "8200", "protocol": "TCP"}]}]


def test_debug_system_allows_one_destination_per_workload():
    pols = {p["metadata"]["name"]: p for p in policies() if p["metadata"].get("namespace") == "debug-system"}
    metrics = "production-debug-mcp-metrics-from-api"
    assert set(pols) == {
        "grant-reaper-to-api",
        "production-debug-to-api",
        "vault-smoke-to-vault",
        metrics,
    }
    # The one way in: the API server (the host Prometheus's pod proxy) to the
    # incident MCP pod's metrics port. CHG-2026-12-05-production-debug-slo.
    assert pols[metrics]["spec"]["endpointSelector"]["matchLabels"] == {
        "app.kubernetes.io/name": "production-debug",
        "app.kubernetes.io/component": "mcp",
    }
    assert pols[metrics]["spec"]["ingress"] == [
        {
            "fromEntities": ["kube-apiserver", "remote-node"],
            "toPorts": [{"ports": [{"port": "9464", "protocol": "TCP"}]}],
        }
    ]
    assert "egress" not in pols[metrics]["spec"]
    for name, p in pols.items():
        if name == metrics:
            continue
        assert "ingress" not in p["spec"], "nothing else may connect into debug-system"
        assert len(p["spec"]["egress"]) == 1
    for name in ("grant-reaper-to-api", "production-debug-to-api"):
        assert pols[name]["spec"]["egress"][0]["toEntities"] == ["kube-apiserver"]
    assert pols["vault-smoke-to-vault"]["spec"]["egress"][0]["toCIDR"] == [f"{vault_ip()}/32"]


def test_policy_selectors_match_the_workload_labels():
    """A selector that matches nothing silently breaks the workload under default deny."""
    smoke = open(os.path.join(ROOT, "scripts", "vault-kubernetes-smoke-test.sh")).read()
    assert "app.kubernetes.io/name: vault-kubernetes-smoke" in smoke
    for path in TENANTS:
        assert "tenant-same-namespace" in open(path).read()
