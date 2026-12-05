"""scripts/ci/check_change_record.py: platform changes carry a change record."""

import importlib.util
import os
import subprocess

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCRIPT = os.path.join(ROOT, "scripts", "ci", "check_change_record.py")
spec = importlib.util.spec_from_file_location("check_change_record", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def test_docs_only_needs_no_record():
    assert check.verdict(["README.md", "docs/monitoring/README.md"], [""])[0]


def test_controlled_change_without_record_fails():
    ok, why = check.verdict(["monitoring/prometheus/rules/vault.yml"], ["fix: rule\n"])
    assert not ok
    assert "monitoring/prometheus/rules/vault.yml" in why


def test_controlled_change_with_record_passes():
    assert check.verdict(
        ["ansible/roles/monitoring/tasks/main.yml", "docs/changes/CHG-2026-12-05-example.md"], [""]
    )[0]


def test_record_must_be_a_change_record_not_any_doc():
    assert not check.verdict(["kubernetes/tenants/app-team-a.yaml", "docs/changes/README.md"], [""])[0]


def test_trailer_exempts_with_a_reason_only():
    assert check.verdict(["terraform/main.tf"], ["refactor\n\nNo-Change-Record: comment only\n"])[0]
    assert not check.verdict(["terraform/main.tf"], ["refactor\n\nNo-Change-Record:\n"])[0]


def test_against_a_real_repository(tmp_path):
    def git(*args):
        subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid") + args,
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("x\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "change")
    (tmp_path / "monitoring").mkdir()
    (tmp_path / "monitoring" / "rule.yml").write_text("a: 1\n")
    git("add", ".")
    git("commit", "-q", "-m", "rule")
    run = lambda: subprocess.run(["python3", SCRIPT, "main", "HEAD"], cwd=tmp_path, capture_output=True, text=True)
    assert run().returncode == 1
    (tmp_path / "docs" / "changes").mkdir(parents=True)
    (tmp_path / "docs" / "changes" / "CHG-2026-12-05-rule.md").write_text("# CHG\n")
    git("add", ".")
    git("commit", "-q", "-m", "record")
    assert run().returncode == 0
