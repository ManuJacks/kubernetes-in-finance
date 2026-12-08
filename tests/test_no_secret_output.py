"""No credential reaches playbook output, in any role or playbook
(CHG-2026-12-07-credential-output-audit).

Ansible prints a task's arguments, loop items, results and, under --diff,
file contents. A task that holds a secret must set no_log, or be listed in
REVIEWED with the reason its output is safe.
"""

import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ANSIBLE = os.path.join(ROOT, "ansible")

# Text that only appears in a task handling credential material.
SECRET_TEXT = re.compile(
    r"client-key-data|client-certificate-data|\.data\.token|data\.token|"
    r"lookup\('ansible\.builtin\.password'|kubeadm_bootstrap_token|kubeadm_certificate_key"
)
# Files whose content is a secret: writing them must not show a diff.
SECRET_DEST = re.compile(
    r"(?i)(\.key\b|token|secret|password|passwd|api-key|-url\b|admin\.conf|kubeconfig|kubernetes-in-finance\.conf)"
)
# Public files that match the pattern above.
PUBLIC_DEST = re.compile(r"\.crt$")
WRITERS = ("copy", "template", "lineinfile", "blockinfile")

# (file, task name) -> why its output holds no secret although it reads one.
REVIEWED = {
    ("ansible/roles/monitoring/tasks/main.yml", "Install the cluster CA for probe TLS verification (CA certificate only)"):
        "extracts only certificate-authority-data, a public certificate",
    ("ansible/roles/monitoring/tasks/main.yml", "Install the cluster CA for Prometheus (CA certificate only)"):
        "extracts only certificate-authority-data, a public certificate",
    ("ansible/roles/monitoring/tasks/main.yml", "Require the healthchecks.io files"):
        "assert with quiet: true; prints the expression and fail_msg, never the value",
    ("ansible/playbooks/07-join-control-planes.yml", "Display control-plane join error"):
        "stderr with the bootstrap token and certificate key patterns masked",
    ("ansible/playbooks/07-join-control-planes.yml", "Stop if control-plane join failed"):
        "reads only the return code",
    ("ansible/roles/vault-kubernetes-prereqs/tasks/main.yml", "Render Kubernetes TokenReview identity"):
        "a ServiceAccount and an empty token Secret manifest; the token is filled in by the cluster",
}


def flatten(tasks, inherited):
    for task in tasks or []:
        if not isinstance(task, dict):
            continue
        no_log = inherited or task.get("no_log") is True
        nested = [k for k in ("block", "rescue", "always") if k in task]
        if nested:
            for key in nested:
                yield from flatten(task[key], no_log)
        else:
            yield task, no_log


def all_tasks():
    for directory, _, files in os.walk(ANSIBLE):
        for name in files:
            path = os.path.join(directory, name)
            rel = os.path.relpath(path, ROOT)
            is_tasks = f"{os.sep}tasks{os.sep}" in path or f"{os.sep}handlers{os.sep}" in path
            is_playbook = os.path.basename(directory) == "playbooks"
            if not name.endswith((".yml", ".yaml")) or not (is_tasks or is_playbook):
                continue
            with open(path) as f:
                doc = yaml.safe_load(f)
            if not isinstance(doc, list):
                continue
            if is_playbook:
                for play in doc:
                    if isinstance(play, dict):
                        for key in ("pre_tasks", "tasks", "post_tasks", "handlers"):
                            for task, no_log in flatten(play.get(key), play.get("no_log") is True):
                                yield rel, task, no_log
            else:
                for task, no_log in flatten(doc, False):
                    yield rel, task, no_log


TASKS = list(all_tasks())


def module_args(task):
    for key, value in task.items():
        if key.split(".")[-1] in WRITERS:
            return key.split(".")[-1], value if isinstance(value, dict) else {}
    return None, {}


def secret_vars():
    """Variables registered or set by a no_log task hold secrets."""
    names = set()
    for _, task, no_log in TASKS:
        if not no_log:
            continue
        if "register" in task:
            names.add(task["register"])
        facts = task.get("ansible.builtin.set_fact") or task.get("set_fact")
        if isinstance(facts, dict):
            names.update(k for k in facts if k != "cacheable")
    return names


def test_the_scan_sees_the_whole_tree():
    files = {rel for rel, _, _ in TASKS}
    assert len(TASKS) > 300
    assert "ansible/roles/monitoring/tasks/main.yml" in files
    assert "ansible/playbooks/07-join-control-planes.yml" in files


def test_tasks_handling_credential_text_set_no_log():
    for rel, task, no_log in TASKS:
        if no_log or (rel, task.get("name")) in REVIEWED:
            continue
        body = yaml.safe_dump(task, width=1000)
        assert not SECRET_TEXT.search(body), f"{rel}: {task.get('name')!r} handles a credential without no_log"


def test_secret_variables_do_not_flow_into_logged_tasks():
    names = secret_vars()
    assert {"kubeadm_bootstrap_token", "monitoring_scrape_token_secret", "monitoring_kubeconfig_raw"} <= names
    for rel, task, no_log in TASKS:
        if no_log or (rel, task.get("name")) in REVIEWED:
            continue
        body = yaml.safe_dump({k: v for k, v in task.items() if k != "register"}, width=1000)
        used = sorted(n for n in names if re.search(rf"\b{re.escape(n)}\b", body))
        assert not used, f"{rel}: {task.get('name')!r} uses {used} without no_log"


def writes_secret_file(task):
    module, args = module_args(task)
    if not module:
        return False
    dest = str(args.get("dest") or args.get("path") or "")
    loop = task.get("loop") if isinstance(task.get("loop"), list) else []
    if "{{ item" in dest and loop:
        targets = [re.sub(r"\{\{ item[^}]*\}\}", str(item), dest) for item in loop]
    else:
        targets = [dest]
    return any(SECRET_DEST.search(t) and not PUBLIC_DEST.search(t) for t in targets)


def test_writing_a_secret_file_never_shows_a_diff():
    for rel, task, no_log in TASKS:
        if writes_secret_file(task) and not no_log and (rel, task.get("name")) not in REVIEWED:
            assert task.get("diff") is False, (
                f"{rel}: {task.get('name')!r} writes a secret file without no_log or diff: false"
            )


def test_reviewed_exceptions_still_exist_and_are_safe():
    present = {(rel, task.get("name")): task for rel, task, _ in TASKS}
    for key in REVIEWED:
        assert key in present, f"stale REVIEWED entry: {key}"
    join_error = present[("ansible/playbooks/07-join-control-planes.yml", "Display control-plane join error")]
    msg = join_error["ansible.builtin.debug"]["msg"]
    assert "regex_replace('[a-z0-9]{6}[.][a-z0-9]{16}', '<token>')" in msg
    assert "regex_replace('[a-f0-9]{64}', '<hex>')" in msg
    hc = present[("ansible/roles/monitoring/tasks/main.yml", "Require the healthchecks.io files")]
    assert hc["ansible.builtin.assert"]["quiet"] is True
    assert "monitoring_hc_ping_url" not in hc["ansible.builtin.assert"]["fail_msg"]
    for name in ("Install the cluster CA for probe TLS verification (CA certificate only)",
                 "Install the cluster CA for Prometheus (CA certificate only)"):
        body = yaml.safe_dump(present[("ansible/roles/monitoring/tasks/main.yml", name)])
        assert "certificate-authority-data" in body and "client-" not in body


def test_no_task_prints_a_secret_with_debug():
    names = secret_vars()
    for rel, task, _ in TASKS:
        debug = task.get("ansible.builtin.debug") or task.get("debug")
        if not debug or (rel, task.get("name")) in REVIEWED:
            continue
        body = yaml.safe_dump(debug, width=1000)
        assert "var" not in debug or debug["var"] not in names, f"{rel}: {task.get('name')!r}"
        assert not [n for n in names if re.search(rf"\b{re.escape(n)}\b", body)], f"{rel}: {task.get('name')!r}"
