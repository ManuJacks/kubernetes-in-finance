"""Playbook 13 does not deploy a stale checkout, and does not judge rules
before Prometheus has evaluated them (CHG-2026-12-30-host-memory-ticket)."""

import os
import subprocess

import pytest
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "scripts", "check-checkout-current.sh")
ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
}


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True)


def commit(cwd, path, text):
    target = cwd / path
    target.parent.mkdir(exist_ok=True)
    target.write_text(text)
    git(cwd, "add", "-A")
    git(cwd, "commit", "-m", f"change {path}")


@pytest.fixture
def repos(tmp_path):
    """An origin with main, and a clone on `development`, both up to date."""
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    git(origin, "init", "-b", "main")
    commit(origin, "monitoring/rules", "1")
    git(tmp_path, "clone", str(origin), str(clone))
    git(clone, "checkout", "-b", "development")
    return origin, clone


def check(clone):
    return subprocess.run([SCRIPT, "ansible", "monitoring"], cwd=clone, env=ENV, capture_output=True, text=True)


def test_a_current_checkout_passes_with_its_own_commits_on_top(repos):
    _, clone = repos
    commit(clone, "monitoring/rules", "local work")
    assert check(clone).returncode == 0


def test_a_checkout_missing_a_merged_change_stops(repos):
    """2026-12-30: main had the change; development and the checkout did not."""
    origin, clone = repos
    commit(origin, "monitoring/rules", "2")
    result = check(clone)
    assert result.returncode == 1
    assert "STALE CHECKOUT: development" in result.stderr and "change monitoring/rules" in result.stderr
    git(clone, "merge", "origin/main")
    assert check(clone).returncode == 0


def test_a_docs_only_difference_does_not_stop_a_deployment(repos):
    origin, clone = repos
    commit(origin, "docs/x.md", "2")
    assert check(clone).returncode == 0


def test_an_unreachable_origin_warns_but_does_not_block_a_repair(repos):
    _, clone = repos
    git(clone, "remote", "set-url", "origin", str(clone / "missing"))
    result = check(clone)
    assert result.returncode == 0 and "could not fetch origin" in result.stderr


def test_playbook_13_runs_the_check_first():
    with open(os.path.join(ROOT, "ansible", "playbooks", "13-monitoring.yml")) as f:
        play = yaml.safe_load(f)[0]
    task = play["pre_tasks"][0]
    assert task["ansible.builtin.command"]["cmd"] == "scripts/check-checkout-current.sh ansible monitoring"
    assert "ignore_errors" not in task and "failed_when" not in task


def test_rule_health_is_retried_past_the_first_evaluation():
    with open(os.path.join(ROOT, "ansible", "roles", "monitoring", "tasks", "main.yml")) as f:
        tasks = yaml.safe_load(f)
    task = next(t for t in tasks if t["name"].startswith("Verify alerting and recording rules"))
    # Rule groups are evaluated every 30 seconds.
    assert task["retries"] * task["delay"] >= 60
    assert "rejectattr('health', 'equalto', 'ok')" in task["until"]
