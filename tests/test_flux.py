"""Flux (ADR-011): what it applies, from where, and what it may not do."""

import os

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FLUX = os.path.join(ROOT, "kubernetes", "flux")


def load(name):
    with open(os.path.join(FLUX, name), encoding="utf-8") as handle:
        return [d for d in yaml.safe_load_all(handle) if d]


def by_kind(docs, kind):
    return {d["metadata"]["name"]: d for d in docs if d["kind"] == kind}


def test_source_is_main_of_this_repository_without_credentials():
    repo = by_kind(load("sync.yaml"), "GitRepository")["kif"]["spec"]
    assert repo["url"] == "https://github.com/ManuJacks/kubernetes-in-finance"
    assert repo["ref"] == {"branch": "main"}
    assert "secretRef" not in repo


def test_every_platform_directory_is_reconciled_and_exists():
    ks = by_kind(load("sync.yaml"), "Kustomization")
    paths = {name: k["spec"]["path"] for name, k in ks.items()}
    assert paths == {
        "kif-admission": "./kubernetes/admission",
        "kif-network-policy": "./kubernetes/network-policy",
        "kif-tenants": "./kubernetes/tenants",
        "kif-supply-chain": "./kubernetes/supply-chain",
        "kif-production-debug": "./kubernetes/production-debug",
        "kif-flux": "./kubernetes/flux",
    }
    for path in paths.values():
        assert os.path.exists(os.path.join(ROOT, path, "kustomization.yaml")), path


def test_tenants_wait_for_the_guard_and_the_baseline():
    tenants = by_kind(load("sync.yaml"), "Kustomization")["kif-tenants"]["spec"]
    assert {d["name"] for d in tenants["dependsOn"]} == {"kif-admission", "kif-network-policy", "kif-supply-chain"}


def test_prune_everywhere_except_flux_itself():
    ks = by_kind(load("sync.yaml"), "Kustomization")
    for name, k in ks.items():
        assert k["spec"]["prune"] is (name != "kif-flux"), name


def test_tenant_namespaces_are_never_pruned():
    """Removing a request must not delete a namespace and its data."""
    for name in os.listdir(os.path.join(ROOT, "kubernetes", "tenants")):
        if not (name.startswith("app-") and name.endswith(".yaml")):
            continue
        with open(os.path.join(ROOT, "kubernetes", "tenants", name), encoding="utf-8") as handle:
            ns = [d for d in yaml.safe_load_all(handle) if d and d["kind"] == "Namespace"]
        assert ns and ns[0]["metadata"]["annotations"]["kustomize.toolkit.fluxcd.io/prune"] == "disabled", name


def test_only_source_kustomize_and_helm_controllers():
    deployments = by_kind(load("gotk-components.yaml"), "Deployment")
    assert set(deployments) == {"source-controller", "kustomize-controller", "helm-controller"}


def test_flux_allow_all_network_policies_are_deleted():
    """Cilium adds allows together: Flux's allow-egress would undo ADR-008."""
    with open(os.path.join(FLUX, "kustomization.yaml"), encoding="utf-8") as handle:
        kustomization = yaml.safe_load(handle)
    deleted = {p["target"]["name"] for p in kustomization["patches"] if "$patch: delete" in p["patch"]}
    shipped = set(by_kind(load("gotk-components.yaml"), "NetworkPolicy"))
    assert shipped <= deleted


def test_controllers_reach_only_named_sources_and_the_api():
    policies = by_kind(load("network-policy.yaml"), "CiliumNetworkPolicy")
    assert set(policies) == {"source-controller", "kustomize-controller", "helm-controller"}
    fqdns = [
        f["matchName"]
        for rule in policies["source-controller"]["spec"]["egress"]
        for f in rule.get("toFQDNs", [])
    ]
    # Git, the chart registry and its blob store, Sigstore for keyless checks.
    assert fqdns == [
        "github.com",
        "ghcr.io",
        "pkg-containers.githubusercontent.com",
        "tuf-repo-cdn.sigstore.dev",
        "rekor.sigstore.dev",
    ]
    for name in ("kustomize-controller", "helm-controller"):
        assert not any("toFQDNs" in r for r in policies[name]["spec"]["egress"]), name
    for policy in policies.values():
        for rule in policy["spec"]["egress"]:
            assert "toEntities" not in rule or rule["toEntities"] == ["kube-apiserver"]
            assert "toCIDR" not in rule and "toCIDRSet" not in rule


PD = os.path.join(ROOT, "kubernetes", "production-debug")


def load_pd(name):
    with open(os.path.join(PD, name), encoding="utf-8") as handle:
        return [d for d in yaml.safe_load_all(handle) if d]


def test_production_debug_chart_is_pinned_and_signature_checked():
    source = by_kind(load_pd("chart-source.yaml"), "OCIRepository")["production-debug"]["spec"]
    assert source["url"] == "oci://ghcr.io/manujacks/charts/production-debug"
    assert set(source["ref"]) == {"digest"}
    assert source["ref"]["digest"].startswith("sha256:") and len(source["ref"]["digest"]) == 71
    verify = source["verify"]
    assert verify["provider"] == "cosign" and "secretRef" not in verify
    (identity,) = verify["matchOIDCIdentity"]
    assert identity["issuer"] == r"^https://token\.actions\.githubusercontent\.com$"
    assert identity["subject"].startswith(
        r"^https://github\.com/ManuJacks/production-debug/\.github/workflows/publish-container\.yml@refs/tags/v"
    )
    assert identity["subject"].endswith("$")


def test_production_debug_release_is_safe():
    release = by_kind(load_pd("helmrelease.yaml"), "HelmRelease")["production-debug"]["spec"]
    assert release["chartRef"] == {"kind": "OCIRepository", "name": "production-debug"}
    # The chart refuses the namespaces it creates; the release lives in kube-system.
    assert release["targetNamespace"] == release["storageNamespace"] == "kube-system"
    assert release["driftDetection"]["mode"] == "enabled"
    image = release["values"]["image"]
    assert image["digest"].startswith("sha256:") and len(image["digest"]) == 71
    assert release["values"]["environment"] == "lab"
    # Only the chart's own values: nothing that loosens a policy.
    assert set(release["values"]) <= {"environment", "image", "grantReaper", "breakglass", "labEgress"}


def test_production_debug_waits_for_the_guard_and_the_baseline():
    ks = by_kind(load("sync.yaml"), "Kustomization")["kif-production-debug"]["spec"]
    assert {d["name"] for d in ks["dependsOn"]} == {"kif-admission", "kif-network-policy"}
