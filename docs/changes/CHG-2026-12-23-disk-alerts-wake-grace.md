# CHG-2026-12-23: a disk alert that measures rate, and a wake grace for the CPU page

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (detective) |
| Related records | [Alert review 2026-12-23](../monitoring/alert-reviews/2026-12-23.md) (Findings 1 and 2, proposals 1 and 5); [PRB-2026-11-22](../problems/PRB-2026-11-22-false-page-after-host-suspend.md) (the same cause: measuring while the VMs wake); [ADR-006](../decisions/ADR-006-alerting-policy.md) (one row renamed, one added) |
| Configuration items | `monitoring/prometheus/rules/resource-limits.yml` (`NodeDiskSpaceFillingFast` renamed `NodeDiskSpaceLow`; `NodeDiskSpaceFullWithin24h` new; `NodeCpuSaturatedCritical` gains a wake grace); `monitoring/prometheus/tests/rules.test.yml` (new cases, and a flaky drill case fixed, below); ADR-006; two documents that named the old alert |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus restarts once (about 10 s). The CPU page can now fire up to 10 minutes later after a wake. A ticket already firing under the old name resolves and fires again under the new one |
| Error budget at approval | Prometheus reads **Healthy**, which is wrong ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)); by the records **Exhausted** until at least 2026-12-31. Allowed under freeze exception 3: host monitoring, off the API path, undone by reverting |
| Requested by | Platform owner, 2026-12-23 ("make the disk alert and wake grace changes"), after the alert review; prepared by Claude |
| Status | **Applied 2026-12-23 19:15Z** (playbook 13, `changed=2 failed=0`). W1 to W4 passed |

## Justification

**Disk.** On 2026-12-18 the host's root disk lost 37 GiB in under 3 hours
(Docker's build cache). The only rate-sounding alert,
`NodeDiskSpaceFillingFast`, has a fixed level as its condition: under 20%
free. It fired that day because the disk was already near 20%. The same
drop on a half-empty disk would have raised nothing until the 90% page. The
alert's name promised a rate it did not measure.

**CPU.** `NodeCpuSaturatedCritical` paged for tf-ha-worker2 at 2026-12-17
04:08, about 4 minutes after the host resumed, and cleared by itself. The
review classed it as not actionable, and the procedure requires a change
for every page that is not.

## Design

### Disk

| Alert | Condition | Severity |
|---|---|---|
| `NodeDiskSpaceLow` (renamed) | Under 20% free, for 10 minutes. Unchanged apart from the name | ticket |
| `NodeDiskSpaceFullWithin24h` (new) | `predict_linear(avail[6h], 24h) < 0`, with at least 180 samples in the window and under 50% free, for 30 minutes | ticket |
| `NodeDiskSpaceCritical` | Unchanged: over 90% full | page |

- **Why a ticket.** A day to empty is a day to find the cause. The 90% page
  still covers "act now".
- **At least 180 samples** (90 minutes at the 30 s scrape). After a wake,
  a few minutes of data would otherwise be extrapolated over a day.
- **Under 50% free.** A disk more than half free has a day's headroom
  whatever the trend. This keeps a large build that is cleaned up within
  the hour from raising a ticket.
- **Not renamed in place.** The new alert does not reuse the old name: a
  reader comparing alert reviews would otherwise find the name meaning two
  different things.

### CPU wake grace

`NodeCpuSaturatedCritical` adds
`and on () (up{job="prometheus"} offset 10m)`. That sample exists only if
Prometheus was awake 10 minutes ago: asleep it records nothing, and the
5-minute lookback does not reach back across a night's gap. It does not
depend on the scrape interval. (A first version counted 18 samples in 10
minutes; it assumed the 30 s scrape and broke the existing 1-minute test.)
The idea is the API SLI's since PRB-2026-11-22: do not judge the platform
on the first minutes of data after a gap.

**Not changed:** `NodeMemoryPressureCritical`. Its one page after a resume
in the 12-05 review (2026-12-02 00:44, 2 hours) was real. The CPU ticket
(`NodeCpuHighUtilizationWarning`, 10 minutes `for`) needs no grace.

### A flaky test, fixed in passing

The existing `WorkloadRecoveryDrillOverdue` case failed in 2 of 3 local
runs once the new cases were added (it passed 3 of 3 alone). The alert
reads `platform_drill:age_seconds`, which is recorded in a different rule
group, and promtool evaluates groups concurrently. When the alert's group
goes first, the alert becomes active one evaluation late and is still
pending at exactly its 1-hour `for`. The case now evaluates at 61 minutes.
The rule is unchanged: live, a ticket an evaluation late costs nothing.

## Evidence before the change

Each new condition evaluated on the live data that remain (2026-12-07 17:00
to 2026-12-23 18:00, 3-minute step), without `for`:

| Condition | True | With `for` |
|---|---|---|
| `NodeDiskSpaceFullWithin24h` | Host, 12-18 16:21 to 20:57. tf-ha-worker1, 12-17 05:48 to 06:06 | One ticket, host, about 12-18 16:51. The worker1 blip (18 min) stays under 30 minutes |
| CPU over 95%, old rule | 4 times, each within minutes of a wake: 12-12 16:57 (worker2), 12-17 04:03 (worker2, the page), 12-21 05:03 (host and worker1) and 17:09 (worker1) | One page (12-17) |
| CPU over 95%, with the grace | **None** | None |

The rate ticket would have come about 70 minutes **after** the level
ticket on 12-18, because the disk was already near 20%. Its value is on a
disk that is not.

## Test plan

| # | Test | Pass when |
|---|---|---|
| W1 | promtool, all seven files as in CI; the affected cases 5 runs in 5. New cases in `rules.test.yml`: the 12-18 fall fires `NodeDiskSpaceFullWithin24h` at 220 minutes (pending at 180); a 1 GB-a-day decline and a disk more than half free do not; 60 samples after a gap do not. The 12-17 resume: no CPU page during the grace; a node still saturated after it pages | CI green |
| W2 | `pytest` (all), including ADR-006's inventory and the coverage inventory | All pass |
| W3 | After playbook 13 | Rules load `ok`. `NodeDiskSpaceLow` and `NodeDiskSpaceFullWithin24h` inactive (host 38% free). `NodeCpuSaturatedCritical` inactive |
| W4 | The next host resume | No CPU page in the first 10 minutes (`ALERTS` for `NodeCpuSaturatedCritical` stays empty) |

## Implementation (owner)

After the merge, from a checkout pulled past it (W3, below):

```bash
git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

## Backout

Revert and re-run playbook 13.

## Results (2026-12-23)

| # | Result |
|---|---|
| W1 | CI green on #80 (8 of 8 checks) |
| W2 | 303 passed, 1 skipped |
| W3 | The first run of playbook 13 reported `changed=0`: it ran from a checkout not yet pulled past #80, so it deployed the old rules. Pulled, then run again at 19:15Z: `ok=41 changed=2 failed=0`. At 19:16Z all four rules `ok` and inactive: `NodeCpuSaturatedCritical` (with the grace), `NodeDiskSpaceLow`, `NodeDiskSpaceFullWithin24h`, `NodeDiskSpaceCritical`. `NodeDiskSpaceFillingFast` is gone |
| W4 | **Pass, checked 2026-12-28.** No CPU page, pending or firing, after any resume since: 12-23 20:51Z, 12-25 12:08Z, 12-27 17:26Z, 12-28 20:35Z (`ALERTS{alertname="NodeCpuSaturatedCritical"}` empty from 12-23 19:15Z to 12-28 20:46Z) |

**What W4 does not show.** On the last three resumes the 5-minute CPU
figure started at up to 99% (worker1, 12-25) and was below 90% within two
minutes, so the old rule (`for: 5m`) would probably not have paged either.
The evidence that the grace itself works is the `promtool` replay of 12-17
(W1).

**Lesson from W3.** `changed=0` from a playbook that should deploy a change
means it did not. The play applies whatever the working copy holds, so the
owner step is now: pull `development` (synced with `main`) first.

Also in the results pull request: the Grafana KPI panel said the API SLO was
99.9%; it is 99% of awake time (the [policy](../observability/error-budget-policy.md)
and the monitoring README always said so). Corrected.
