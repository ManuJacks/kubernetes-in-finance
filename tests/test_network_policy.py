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


def test_no_policy_opens_a_broad_path():
    broad_entities = {"world", "all", "cluster", "host", "remote-node"}
    for p in policies():
        for direction in ("ingress", "egress"):
            for rule in p["spec"].get(direction, []):
                ents = set(rule.get("toEntities", []) + rule.get("fromEntities", []))
                assert not ents & broad_entities, f"{p['metadata']['name']}: broad entity {ents & broad_entities}"
                for cidr in rule.get("toCIDR", []) + rule.get("fromCIDR", []):
                    assert cidr.endswith("/32"), f"{p['metadata']['name']}: CIDR {cidr} wider than one host"
                assert "toCIDRSet" not in rule and "fromCIDRSet" not in rule
                if "toEntities" in rule or "toCIDR" in rule:
                    assert rule.get("toPorts"), f"{p['metadata']['name']}: entity or CIDR allow without a port"


def test_every_tenant_reaches_only_its_own_namespace():
    for path in TENANTS:
        ns = [d for d in docs(path) if d["kind"] == "Namespace"][0]["metadata"]["name"]
        (pol,) = [d for d in docs(path) if d.get("kind") == "CiliumNetworkPolicy"]
        assert pol["metadata"]["namespace"] == ns
        spec = pol["spec"]
        assert spec["endpointSelector"] == {}
        assert spec["ingress"] == [{"fromEndpoints": [{}]}]
        assert spec["egress"] == [{"toEndpoints": [{}]}]


def test_debug_system_allows_one_destination_per_workload():
    pols = {p["metadata"]["name"]: p for p in policies() if p["metadata"].get("namespace") == "debug-system"}
    assert set(pols) == {"grant-reaper-to-api", "production-debug-to-api", "vault-smoke-to-vault"}
    for p in pols.values():
        assert "ingress" not in p["spec"], "nothing may connect into debug-system"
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
