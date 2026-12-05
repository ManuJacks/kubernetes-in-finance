"""The API error budget (docs/observability/error-budget-policy.md)."""

import os
import re

import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RULES = os.path.join(ROOT, "monitoring", "prometheus", "rules")
POLICY = os.path.join(ROOT, "docs", "observability", "error-budget-policy.md")

WINDOW = re.compile(
    r"^\(vector\(1\) and on \(\) \(vector\(time\(\)\) >= (\d+) and vector\(time\(\)\) < (\d+)\)\)"
    r"\s+# (CHG-\d{4}-\d{2}-\d{2}-[a-z0-9-]+)$"
)
EMPTY = "vector(1) == 0"
MAX_WINDOW = 4 * 3600
MAX_PER_30_DAYS = 8 * 3600


def rule(path, record):
    with open(path, encoding="utf-8") as handle:
        doc = yaml.safe_load(handle)
    for group in doc["groups"]:
        for item in group["rules"]:
            if item.get("record") == record:
                return item["expr"]
    raise AssertionError(f"{record} not in {path}")


def windows():
    expr = rule(os.path.join(RULES, "planned-maintenance.yml"), "kif:planned_maintenance:active").strip()
    if expr == EMPTY:
        return []
    found = []
    for line in expr.splitlines():
        line = line.strip()
        if line == "or":
            continue
        match = WINDOW.match(line)
        assert match, f"planned maintenance line not in the required form: {line!r}"
        found.append((int(match.group(1)), int(match.group(2)), match.group(3)))
    return found


def test_maintenance_windows_are_bounded_and_named():
    found = windows()
    for start, end, change in found:
        assert start < end, change
        assert end - start <= MAX_WINDOW, f"{change}: windows are at most 4 hours"
        record = os.path.join(ROOT, "docs", "changes", f"{change}.md")
        assert os.path.exists(record), f"{change}: no change record"
    for start, _, change in found:
        in_30_days = sum(
            min(e, start + 30 * 86400) - max(s, start)
            for s, e, _ in found
            if s < start + 30 * 86400 and e > start
        )
        assert in_30_days <= MAX_PER_30_DAYS, f"{change}: more than 8 hours of maintenance in 30 days"


def test_maintenance_windows_do_not_overlap():
    found = sorted(windows())
    for (_, end, first), (start, _, second) in zip(found, found[1:]):
        assert end <= start, f"{first} overlaps {second}"


def test_slo_counts_only_awake_time_outside_grace_and_maintenance():
    expr = rule(os.path.join(RULES, "api-availability-slo.yml"), "sli:api_availability:good_ratio_30s")
    assert 'avg_over_time(probe_success{job="api-vip"}[30s])' in expr
    assert 'count_over_time(probe_success{job="api-vip"}[5m]) >= 25' in expr
    assert "kif:planned_maintenance:active" in expr


def test_policy_states_the_same_objective_as_the_rules():
    with open(POLICY, encoding="utf-8") as handle:
        policy = handle.read()
    remaining = rule(os.path.join(RULES, "api-availability-slo.yml"), "slo:api_availability:error_budget_remaining_ratio")
    assert "/ 0.01" in remaining
    assert "**99%**" in policy
    for threshold in ("0.056", "0.0233"):
        assert threshold in policy


# Records under the policy ("Every change record states the budget"). The
# policy took effect on 2026-11-30 (decision "first state, freeze").
CHANGES = os.path.join(ROOT, "docs", "changes")
INCIDENTS = os.path.join(ROOT, "docs", "incidents")
POLICY_START = "2026-11-30"
# Implemented at 00:19Z on 2026-11-30, before the policy merged (05:13Z).
BEFORE_POLICY = {"CHG-2026-11-30-golden-path-onboarding.md"}
# The change that defines the budget: there was no state to state yet.
DEFINES_POLICY = "CHG-2026-11-30-realistic-error-budget.md"
BUDGET_ROW = re.compile(r"(?m)^\| Error budget at approval \| (.+) \|$")
STATE = re.compile(r"\*\*(Healthy|Low|Exhausted|Not enough data)\*\*")
FREEZE_ALLOWANCE = re.compile(r"exceptions? [123]\b|\*\*Error budget exception\*\*")


def _records(directory, prefix):
    for name in sorted(os.listdir(directory)):
        match = re.match(prefix + r"-(\d{4}-\d{2}-\d{2})-", name)
        if match and match.group(1) >= POLICY_START:
            with open(os.path.join(directory, name), encoding="utf-8") as handle:
                yield name, handle.read()


def test_change_records_state_the_budget():
    missing = [
        name
        for name, text in _records(CHANGES, "CHG")
        if name not in BEFORE_POLICY and not BUDGET_ROW.search(text)
    ]
    assert not missing, f"no 'Error budget at approval' row: {missing}"


def test_budget_row_names_a_state_and_a_freeze_allowance():
    for name, text in _records(CHANGES, "CHG"):
        if name == DEFINES_POLICY:
            continue
        for row in BUDGET_ROW.findall(text):
            state = STATE.search(row)
            assert state, f"{name}: the budget row names no state in bold"
            if state.group(1) == "Exhausted":
                assert FREEZE_ALLOWANCE.search(row), (
                    f"{name}: changed during a freeze without citing exception 1-3 "
                    "or the owner's **Error budget exception**"
                )


def test_incident_records_state_the_budget_consumed():
    missing = [
        name
        for name, text in _records(INCIDENTS, "INC")
        if "Error budget consumed" not in text
    ]
    assert not missing, f"incident records without 'Error budget consumed': {missing}"


def test_exemption_list_is_still_needed():
    names = {name for name, _ in _records(CHANGES, "CHG")}
    assert BEFORE_POLICY | {DEFINES_POLICY} <= names, "an exempted record no longer exists"
