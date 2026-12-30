# CHG-2026-12-14: Prometheus keeps 35 days, and says when it cannot

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (corrective) |
| Related records | [PRB-2026-12-14-prometheus-size-retention](../problems/PRB-2026-12-14-prometheus-size-retention.md) actions 1 to 3; [error budget policy, 2026-12-14](../observability/error-budget-policy.md); [ADR-006](../decisions/ADR-006-alerting-policy.md) (two rows) |
| Configuration items | `ansible/roles/monitoring/defaults/main.yml` (`monitoring_retention_size` 1GB → 10GB); `monitoring/prometheus/rules/prometheus-storage.yml` and its promtool tests (new); `tests/test_prometheus_retention.py` (new); CI promtool step; `docs/monitoring/README.md` |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Prometheus restarts once (about 10 s). Its volume may grow to about 4 GB over 35 days (10 GB cap) on a host disk with 98 GB free; `NodeDiskSpaceFillingFast` and `NodeDiskSpaceCritical` watch the host disk. Data already deleted is not recovered |
| Error budget at approval | Prometheus reads **Healthy**, +46.5 min over 77.5 counted hours (2026-12-14 19:20Z), but that reading is the defect this change fixes. By the records: **Exhausted** until at least 2026-12-31 (PRB-2026-12-14, Impact). Allowed under freeze exception 1 (a fix for what corrupted the budget's measurement) and exception 3 (host monitoring, off the API path; undone in one step) |
| Requested by | Platform owner, 2026-12-14 ("start on 1 and 2"); prepared by Claude |
| Status | **Applied 2026-12-15 04:55Z** (playbook 13, `failed=0`). T1 to T4 passed (T4 checked 2026-12-28, due 2026-12-21) |

## Justification

The size cap of 1 GB held about 7 days of data, not the 35 configured as
retention time, and deleted the error budget's history without any alert.
Since 2026-12-10 the budget has read healthy during a freeze that, by the
records, still holds. See the problem record.

## Design

- **Time is the binding limit.** `retention.time` stays 35 days. The size
  cap becomes 10 GB: the measured rate (about 115 MB a day on 2026-12-14)
  needs about 4 GB for 35 days, and the test asks for at least twice that
  (8 GB). 10 GB is 10% of the host disk that is free.
- **Before data is lost:** `PrometheusStorageNearSizeCap`, a ticket when
  storage (blocks, WAL and head chunks) is over 80% of the cap for an hour.
  The cap comes from Prometheus's own `prometheus_tsdb_retention_limit_bytes`,
  so the alert follows whatever cap is configured; with no cap (0) it is
  silent.
- **After:** `PrometheusDataDeletedBySize`, a ticket on any deletion by
  size.
- **The test** (`tests/test_prometheus_retention.py`): retention time is at
  least the longest SLO window in the rules (30 days); the size cap is at
  least retention time × measured rate × 2; both flags reach Prometheus; the
  alerts exist. Mutation: restoring 1GB fails it.

## Implementation (owner)

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

The run must end with `failed=0`.

## Test plan

| # | Test | Pass when |
|---|---|---|
| T1 | CI: `prometheus-storage.test.yml` (2026-12-14 replayed: quiet at 77%, ticket an hour after crossing 80%; no cap, no alert; a deletion tickets at once and clears after an hour). `test_prometheus_retention.py`; ADR-006 inventory test | CI green |
| T2 | After playbook 13: `prometheus_tsdb_retention_limit_bytes` | 10737418240 (Prometheus reads `10GB` as 10 GiB; see Results) |
| T3 | `prometheus:storage_used:ratio_of_size_cap` | About 0.08; neither storage alert firing |
| T4 | 2026-12-21, a week later: `prometheus_tsdb_lowest_timestamp_seconds` | Still 2026-12-07 16:11Z (nothing more deleted); `prometheus_tsdb_size_retentions_total` unchanged |

## Backout

Revert and re-run playbook 13. Lowering the cap deletes data again at the
next compaction, so back out only for a host disk emergency.

## Results (2026-12-15)

| # | Result |
|---|---|
| T1 | CI green on #73 |
| T2 | Playbook 13 `ok=41 changed=4 failed=0`; Prometheus restarted at about 04:55Z. Flags: `retention.time` 5w, `retention.size` 10GiB; `prometheus_tsdb_retention_limit_bytes` 10737418240 |
| T3 | `prometheus:storage_used:ratio_of_size_cap` 0.072 (7.2%). Both storage rules loaded `ok`, both inactive. `prometheus_tsdb_lowest_timestamp_seconds` still 2026-12-07 16:11:02Z (the restart deleted nothing); `prometheus_tsdb_size_retentions_total` 0 since the restart |
| T4 | **Pass, checked 2026-12-28 20:46Z, a week late.** `prometheus_tsdb_lowest_timestamp_seconds` still 2026-12-07 16:11:02Z, so nothing has been deleted. `prometheus_tsdb_size_retentions_total` never above 0 in the last 13 days. Storage is at 13.2% of the cap |

Prometheus's size units are powers of 2, so `10GB` is 10 GiB, 7% more than
the design's 10 GB. The difference is harmless (it is still about 10% of
the free host disk), and the test checks the configured string against a
decimal figure, so it errs on the safe side. T2's expected value was
written in decimal; the cap behaves as designed.
