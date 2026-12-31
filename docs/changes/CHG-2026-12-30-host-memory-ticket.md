# CHG-2026-12-30: host memory ticket at 92%; two playbook 13 fixes

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [Capacity model](../architecture/capacity-model.md); [INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md); [ADR-006](../decisions/ADR-006-alerting-policy.md); [CHG-2026-12-23](CHG-2026-12-23-disk-alerts-wake-grace.md) (W3: the first stale checkout) |
| Configuration items | `NodeMemoryPressureWarning` in `resource-limits.yml`; playbook 13 and role `monitoring` (rule check); `scripts/check-checkout-current.sh` (new) |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus restarts once. The host's RAM ticket comes later than before; the page, the headroom ticket and the predictive page do not change. Playbook 13 can now refuse to run; one variable overrides it |
| Error budget at approval | By the records **Exhausted** until at least 2026-12-31 ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)). Allowed under freeze exception 3: host monitoring, off the API path, undone by reverting |
| Requested by | Platform owner, 2026-12-30; prepared by Claude |
| Status | **Built and tested. Not applied.** Owner step below |

## Host memory ticket: 85% to 92%, on the host only

The host runs the owner's desktop beside the VMs, so high RAM use is normal
there. Measured 2026-12-07 to 12-30, while awake (5-minute samples):

| Host RAM in use | Share of time |
|---|---|
| Above 85% (old limit) | 8.5% |
| Above 90% | 0.2% |
| Above 92% (new limit) | 0% (peak 91.1%) |

The ticket fired for about 8 hours in that time, always for the host.

| Option | Decision |
|---|---|
| **Host at 92%, cluster nodes stay at 85%** | **Chosen** by the owner |
| 95% | Rejected: `NodeMemoryPressureCritical` pages at 95% after 2 minutes, so a 5-minute ticket would arrive after it |
| Raise it for every node | Rejected: the workers have 1.5 GiB, and worker2 ran out on 2026-11-22 |

**What is given up.** On 2026-12-01 the 85% ticket came 32 minutes before the
OOM kill; at 92% it would have come later. Since then swap has grown from 8
to 24 GiB, and two alerts watch RAM and swap together:
`HostMemoryHeadroomLow` (under 6 GiB) and `HostMemoryExhaustionPredicted`,
which backtests to 27 minutes before that kill.

## Playbook 13 fixes

1. **A stale checkout stops the play.** On 2026-12-23 and 2026-12-30 it ran
   from a checkout without the merged change, deployed the old version and
   ended with `changed=0 failed=0`. It now stops if `origin/main` has
   `ansible/` or `monitoring/` commits the checkout lacks. Local commits and
   docs-only differences pass. Without network it warns and goes on.
   Override: `-e monitoring_allow_stale_checkout=true`.
2. **The rule check waits for the first evaluation.** On 2026-12-30 the play
   failed right after restarting Prometheus; a minute later all 115 rules
   were `ok`. A rule's health is `unknown` until its group is first
   evaluated, up to 30 seconds after a start, and the check ran once. It now
   retries for a minute, and still fails if a rule stays unhealthy.

## Implementation (owner)

After the merge, with `development` synced:

```bash
git fetch && git merge origin/main && git push
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

## Test plan

| # | Test | Pass when |
|---|---|---|
| M1 | CI: `promtool` (host at 91% quiet, at 93% a ticket; a node at 86% a ticket); `tests/test_deploy_checks.py` (real git repositories) | CI green |
| M2 | The play | `changed` above 0, `failed=0` on the first run, although Prometheus restarts |
| M3 | `NodeMemoryPressureWarning` in `/api/v1/rules` | Contains `job="node"` and `0.92`; health `ok` |

## Backout

Revert and re-run playbook 13.
