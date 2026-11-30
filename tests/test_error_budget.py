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
