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


HIGH = "| Risk | **High, platform-wide.** Fresh etcd snapshot first: /var/backups/etcd/... |\n"
LOW = "| Risk | **Low.** |\n"


def test_hypervisor_change_needs_a_high_platform_wide_record():
    """PRB-2026-11-22-hypervisor action 6 (GOVERNANCE_MODEL.md 3.2)."""
    chg = "docs/changes/CHG-2026-12-08-resize.md"
    ok, why = check.verdict(["terraform/main.tf", chg], [""], read=lambda p: LOW)
    assert not ok and "High" in why
    assert check.verdict(["terraform/main.tf", chg], [""], read=lambda p: HIGH)[0]


def test_high_risk_alone_is_not_enough_without_the_snapshot():
    chg = "docs/changes/CHG-2026-12-08-resize.md"
    assert not check.verdict(["scripts/multipass-node.sh", chg], [""], read=lambda p: "| Risk | **High** |\n")[0]


def test_multipass_scripts_need_a_record_although_scripts_are_not_controlled():
    assert check.verdict(["scripts/onboard-tenant.py"], [""])[0]
    ok, why = check.verdict(["scripts/multipass-node.sh"], [""])
    assert not ok and "scripts/multipass-node.sh" in why


def test_other_controlled_changes_need_no_rating():
    chg = "docs/changes/CHG-2026-12-08-rule.md"
    assert check.verdict(["monitoring/prometheus/rules/vault.yml", chg], [""], read=lambda p: LOW)[0]


def test_platform_wide_rating_is_read_from_the_head_of_the_range(tmp_path):
    def git(*args):
        subprocess.run(("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid") + args,
                       cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("x\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "change")
    (tmp_path / "terraform").mkdir()
    (tmp_path / "terraform" / "main.tf").write_text("# vm\n")
    (tmp_path / "docs" / "changes").mkdir(parents=True)
    record = tmp_path / "docs" / "changes" / "CHG-2026-12-08-vm.md"
    record.write_text("# CHG\n\n" + LOW)
    git("add", ".")
    git("commit", "-q", "-m", "vm")
    run = lambda: subprocess.run(["python3", SCRIPT, "main", "HEAD"], cwd=tmp_path, capture_output=True, text=True)
    assert run().returncode == 1
    record.write_text("# CHG\n\n" + HIGH)
    git("add", ".")
    git("commit", "-q", "-m", "rated")
    assert run().returncode == 0
