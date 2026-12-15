"""Image supply chain (ADR-012): what tenants may run, and how it is checked."""

import datetime
import fnmatch
import glob
import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SC = os.path.join(ROOT, "kubernetes", "supply-chain")
LIST = os.path.join(ROOT, "scripts", "supply-chain", "images.txt")
VERIFY = os.path.join(ROOT, "scripts", "supply-chain", "verify-images.sh")
DIGEST = re.compile(r"^[a-z0-9.\-/]+@sha256:[0-9a-f]{64}$")
SIGNERS = {"chainguard": "chainguard-images", "manujacks-release": "manujacks-releases"}


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def listed():
    rows = []
    for line in read(LIST).splitlines():
        if line.strip() and not line.startswith("#"):
            rows.append(tuple(line.split()))
    return rows


def policies():
    return {d["metadata"]["name"]: d for d in yaml.safe_load_all(read(os.path.join(SC, "cluster-image-policies.yaml"))) if d}


def glob_match(pattern, image):
    # Sigstore globs: "**" crosses path segments.
    return fnmatch.fnmatchcase(image.split("@")[0], pattern.replace("**", "*"))


def test_listed_images_are_pinned_signed_and_scanned_or_exempt_with_a_date():
    rows = listed()
    assert rows
    for image, signer, scan in rows:
        assert DIGEST.match(image), image
        assert signer in SIGNERS, image
        if scan != "required":
            match = re.fullmatch(r"exempt-until=(\d{4}-\d{2}-\d{2}):(SC-\d+)", scan)
            assert match, f"{image}: scan must be 'required' or exempt-until=DATE:SC-n"
            until = datetime.date.fromisoformat(match.group(1))
            assert datetime.date.today() <= until, f"{image}: exemption {match.group(2)} expired on {until}"
            adr = read(os.path.join(ROOT, "docs", "decisions", "ADR-012-image-verification.md"))
            assert match.group(2) in adr, f"{match.group(2)} is not recorded in ADR-012"


def test_every_listed_image_is_trusted_by_exactly_its_policy():
    pols = policies()
    for image, signer, _ in listed():
        matching = [name for name, p in pols.items() if any(glob_match(g["glob"], image) for g in p["spec"]["images"])]
        assert matching == [SIGNERS[signer]], (image, matching)


def test_ci_and_cluster_trust_the_same_identities():
    script = read(VERIFY)
    pols = policies()
    chainguard = pols["chainguard-images"]["spec"]["authorities"][0]["keyless"]["identities"][0]
    assert f"--certificate-identity={chainguard['subject']}" in script
    release = pols["manujacks-releases"]["spec"]["authorities"][0]["keyless"]["identities"][0]
    assert f"--certificate-identity-regexp={release['subjectRegExp']}" in script
    for p in pols.values():
        for authority in p["spec"]["authorities"]:
            for identity in authority["keyless"]["identities"]:
                assert identity["issuer"] == "https://token.actions.githubusercontent.com"


def test_every_image_tenants_and_drills_use_is_listed():
    allowed = {image for image, _, _ in listed()}
    used = set()
    for path in glob.glob(os.path.join(ROOT, "kubernetes", "tenants", "app-*.yaml")):
        used |= set(re.findall(r"^\s+image: (\S+)$", read(path), re.MULTILINE))
    used |= set(re.findall(r'WEB_IMAGE = "([^"]+)"', read(os.path.join(ROOT, "scripts", "onboard-tenant.py"))))
    for script, pattern in [
        ("scripts/drills/compromised-workload.sh", r'IMAGE="\$\{ATTACKER_IMAGE:-([^}]+)\}"'),
        ("scripts/vault-kubernetes-smoke-test.sh", r'TEST_IMAGE="\$\{VAULT_TEST_IMAGE:-([^}]+)\}"'),
        ("scripts/drills/tenant-onboarding.sh", r'PROBE_IMAGE="([^"]+)"'),
        ("scripts/drills/image-verification.sh", r'(?:CHAINGUARD|RELEASE)="([^"]+)"'),
    ]:
        found = re.findall(pattern, read(os.path.join(ROOT, script)))
        assert found, script
        used |= set(found)
    assert used and used <= allowed, sorted(used - allowed)


def test_tenant_namespaces_opt_in():
    for path in glob.glob(os.path.join(ROOT, "kubernetes", "tenants", "app-*.yaml")):
        ns = [d for d in yaml.safe_load_all(read(path)) if d and d["kind"] == "Namespace"][0]
        assert ns["metadata"]["labels"]["policy.sigstore.dev/include"] == "true", path


def test_unmatched_images_follow_the_policies_mode():
    """warn everywhere until enforcement; then enforce and deny together."""
    modes = {p["spec"].get("mode", "enforce") for p in policies().values()}
    values = yaml.safe_load(read(os.path.join(SC, "policy-controller-values.yaml")))
    no_match = values["webhook"]["configData"]["no-match-policy"]
    assert modes in ({"warn"}, {"enforce"})
    assert no_match == ("warn" if modes == {"warn"} else "deny")
    rendered = read(os.path.join(SC, "policy-controller.yaml"))
    assert f"no-match-policy: {no_match}" in rendered, "re-run scripts/render-policy-controller.sh"


def test_webhook_egress_is_by_name_only():
    policy = yaml.safe_load(read(os.path.join(SC, "network-policy.yaml")))
    for rule in policy["spec"]["egress"]:
        assert "toCIDR" not in rule and "toCIDRSet" not in rule
        assert rule.get("toEntities", ["kube-apiserver"]) == ["kube-apiserver"]
        for fqdn in rule.get("toFQDNs", []):
            assert "matchName" in fqdn, f"wildcard egress: {fqdn}"


def test_images_flux_deploys_in_platform_namespaces_are_listed():
    """The image a platform HelmRelease runs goes through the same CI gate.

    SC-1 (2026-12-15): the list named production-debug v0.2.0 while v0.5.2
    ran, so the running image had never been scanned.
    """
    allowed = {image for image, _, _ in listed()}
    found = 0
    for path in glob.glob(os.path.join(ROOT, "kubernetes", "**", "*.yaml"), recursive=True):
        for doc in yaml.safe_load_all(read(path)):
            if not doc or doc.get("kind") != "HelmRelease":
                continue
            image = doc.get("spec", {}).get("values", {}).get("image", {})
            if not image.get("digest"):
                continue
            chart = doc["spec"].get("chartRef", doc["spec"].get("chart", {})).get("name", doc["metadata"]["name"])
            repo = image.get("repository", f"ghcr.io/manujacks/{chart}")
            assert f"{repo}@{image['digest']}" in allowed, (path, repo, image["digest"])
            found += 1
    assert found, "no HelmRelease with a pinned image digest found"
