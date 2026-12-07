"""Regressions for INC-2026-11-22-worker2-memory (docs/incidents/)."""

import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROLES = os.path.join(ROOT, "ansible", "roles")


def role_files():
    for dirpath, _, files in os.walk(ROLES):
        for name in files:
            if name.endswith((".yml", ".yaml", ".j2")):
                yield os.path.join(dirpath, name)


def test_no_role_downloads_into_tmp():
    """/tmp is tmpfs on the nodes: anything left there is held in RAM."""
    offenders = []
    for path in role_files():
        with open(path) as f:
            for number, line in enumerate(f, 1):
                if re.search(r"""(_dir|dest|path)\s*:\s*["']?/tmp/""", line):
                    offenders.append(f"{os.path.relpath(path, ROOT)}:{number}: {line.strip()}")
    assert not offenders, "role writes persistent files under /tmp:\n" + "\n".join(offenders)


def test_nodes_do_not_run_background_apt():
    with open(os.path.join(ROLES, "node-hygiene", "tasks", "main.yml")) as f:
        tasks = yaml.safe_load(f)
    by_name = {t["name"]: t for t in tasks}
    periodic = by_name["Disable periodic APT updates and unattended upgrades"]["ansible.builtin.copy"]["content"]
    assert 'Update-Package-Lists "0"' in periodic
    assert 'Unattended-Upgrade "0"' in periodic
    timers = by_name["Stop and disable APT timers and the unattended-upgrades service"]
    assert {"apt-daily.timer", "apt-daily-upgrade.timer"} <= set(timers["loop"])
    assert timers["ansible.builtin.systemd_service"]["enabled"] is False
    motd = by_name["Find login MOTD scripts that run apt or network checks"]["ansible.builtin.find"]
    assert "90-updates-available" in motd["patterns"]


PLAYBOOKS = os.path.join(ROOT, "ansible", "playbooks")


def plays(name):
    with open(os.path.join(PLAYBOOKS, name)) as f:
        return yaml.safe_load(f)


def test_load_balancers_get_node_hygiene_too():
    """PRB-2026-11-22-node-memory action 8: 02-load-balancers.yml did not include it."""
    for playbook, hosts in (("01-common.yml", "kubernetes"), ("02-load-balancers.yml", "load_balancers")):
        play = next(p for p in plays(playbook) if p["hosts"] == hosts)
        assert play["roles"][0] == "node-hygiene", playbook


def test_etcd_tools_only_on_control_planes():
    """PRB-2026-11-22-node-memory action 7."""
    by_hosts = {}
    for play in plays("01-common.yml"):
        by_hosts.setdefault(play["hosts"], []).append(play)
    roles = lambda hosts: [r for p in by_hosts.get(hosts, []) for r in p.get("roles", [])]
    assert "etcd-tools" not in roles("kubernetes")
    assert "etcd-tools" not in roles("workers")
    assert "etcd-tools" in roles("control_plane")
    removed = [t for p in by_hosts["workers"] for t in p.get("tasks", []) if t.get("ansible.builtin.file", {}).get("state") == "absent"]
    assert any(t.get("loop") == ["etcdctl", "etcdutl"] for t in removed)


def test_patch_run_is_one_vm_at_a_time_and_drains_first():
    """PRB-2026-11-22-node-memory action 4: docs/runbooks/node-patching.md."""
    book = plays("21-patch-nodes.yml")
    nodes = next(p for p in book if p["name"] == "Patch Kubernetes nodes")
    lbs = next(p for p in book if p["name"] == "Patch load balancers")
    for play in (nodes, lbs):
        assert play["serial"] == 1 and play["max_fail_percentage"] == 0
        apt = next(t for t in play["tasks"] if "ansible.builtin.apt" in t)["ansible.builtin.apt"]
        assert apt["upgrade"] == "safe", "held Kubernetes packages must stay held"
    names = [t["name"] for t in nodes["tasks"]]
    order = ["Take a fresh etcd snapshot before touching a control plane", "Drain the node",
             "Apply package updates (held packages stay)", "Reboot", "Wait for the node to be Ready",
             "Uncordon the node"]
    assert [n for n in names if n in order] == order


def test_patch_run_needs_an_explicit_group_and_a_healthy_cluster():
    book = plays("21-patch-nodes.yml")
    pre = next(p for p in book if p["name"] == "Preflight")["tasks"][0]["ansible.builtin.assert"]
    assert "patch_group is defined" in pre["that"]
    health = next(p for p in book if p["name"] == "Cluster health before patching")["tasks"][1]
    assert {"not_ready | length == 0", "cordoned | length == 0"} <= set(health["ansible.builtin.assert"]["that"])
