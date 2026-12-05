# INC-2026-11-25: etcd backup monitoring blind for 70 hours; the RPO page claimed a breach it could not see

Written with the production-debug Incident template on 2026-12-05, from
Prometheus history only. Nobody recorded it at the time. The
[alert review of 2026-12-05](../monitoring/alert-reviews/2026-12-05.md)
found it (Finding 1).

| Field | Value |
|---|---|
| State | Resolved (why the collector stopped is not established) |
| Short description | The host-side etcd backup collector stopped reporting for about 70 hours. `EtcdBackupRPOAtRisk` paged 11 times saying the RPO was breached. Whether it was breached is unknown |
| Configuration item | `etcd-backup-collector` container on the host (`monitoring/collectors/etcd-backup-metrics.sh`), reading `/srv/k8s-etcd-backups` |
| Assignment group | Platform Engineering |
| Impact | **3 - Low**: no data lost, the API never affected. For 70 hours nobody could tell whether a restore would meet the 1-hour RPO |
| Urgency | **2 - Medium** |
| Priority | **4 - Low (Sev 4)** by the severity matrix. Lab platform: no customers or business services exist |
| Detected by | `EtcdBackupCollectorStale` (ticket) from 11-25 about 04:20 UTC, and `EtcdBackupRPOAtRisk` (page): 11 episodes from 11-25 07:28 to 11-28 02:10 UTC, one per awake period |
| Caused by | The collector stopped writing its metrics file (why is not established). node_exporter kept serving the last file, so the newest-snapshot timestamp froze and its age grew |
| Resolution code | The collector resumed at 11-28 02:08 UTC, when the owner applied the monitoring playbook for the Vault alerts (`d379fa1`) and the stack restarted. A side effect, not a fix: nobody had acted on the pages |
| Error budget consumed | 0 minutes: not on the API path. The policy did not exist yet (it starts 2026-11-30) |

## Description (business impact)

For 70 hours the platform could not tell whether its etcd backups met the
1-hour RPO. The page said they did not. That claim was based on a frozen
measurement. The backups themselves probably kept running: when the collector came back, the store held 167
snapshots, about what three nodes produce in three days of hourly runs. No
restore was needed in that time.

## Work notes (UTC), from Prometheus

| Time | Observation | Classification | Source |
|---|---|---|---|
| 11-24 22:00 | Last values of the per-node `etcd_backup_last_run_success`: all three nodes 1, last run 33 minutes earlier. The snapshot count is 133 | fact | Prometheus |
| 11-25 ~04:10 | The collector's last report (`etcd_backup_collector_last_run_timestamp_seconds`). From here every etcd backup metric is a frozen copy | fact | Prometheus |
| 11-25 07:28 | First `EtcdBackupRPOAtRisk` page; the "age" is the time since the frozen timestamp | fact | `ALERTS` |
| 11-25 to 11-28 | The collector age grows to 226,294 s (62.9 h) at 11-27 19:00. The snapshot count shows 137 throughout. Pages in each awake period | fact | Prometheus |
| 11-27 20:18 to 11-28 00:01 | Host suspended. The collector is still frozen after the resume, so a suspend and resume did not clear the hang | fact | gap in `count(up)` |
| 11-28 02:06 | Prometheus restarts (`process_start_time_seconds`); the new Vault probe reports from 02:07. The monitoring playbook was applied for `d379fa1` ("page when Vault is sealed or down", committed 21:08 EST, 02:08 UTC) | fact | Prometheus, git |
| 11-28 02:08 | The collector reports again (`etcd_backup_collector_last_run_timestamp_seconds`). The newest snapshot is 18 minutes old, and the store holds 167 snapshots | fact | Prometheus |
| 11-28 02:08 | The backups probably ran on schedule throughout; the measurement, not the backups, stopped | inference | the snapshot count against 3 nodes × hourly × 3-day retention |
| 2026-12-05 | Container `kif-monitoring-etcd-backup-collector-1`: restart policy `unless-stopped`, 0 restarts. A script that exited would have been restarted. So the script most likely hung, or the container was stopped and started by hand | inference | `docker inspect` |

## Cause

**Not established.** The collector is a `/bin/sh` loop with `set -eu`, in a
container with `restart: unless-stopped` and 0 restarts. If the script had
crashed, Docker would have restarted it within seconds. So it either hung
or was stopped and later started. The container logs from that time are
gone (it was recreated on 2026-12-05).

## Contributing factors

1. **The page stated something it could not know.** `EtcdBackupRPOAtRisk`
   computed the age from a timestamp that a dead collector had frozen. The
   collector ticket was correct, but the page claimed more than the data
   showed.
2. **Neither the ticket nor the 11 pages were acted on for three days.** DR
   preparation was going on at the same time (11-27 and 11-28). Nothing
   shows that anyone looked.
3. **Nobody opened a record.** As with
   [INC-2026-12-01](INC-2026-12-01-host-memory-exhaustion.md), the alerts
   fired and the incident went unrecorded. This is the second time.
4. **The [assurance table](../assurance/PLATFORM_ASSURANCE.md) said the RPO
   alert had never fired on a real stale backup.** It had fired 11 times,
   on a stale *measurement*. The claim was not checked against the alert
   history.

## Actions

| # | Action | Owner | State |
|---|---|---|---|
| 1 | `EtcdBackupRPOAtRisk` fires only while the collector is fresh. A new page, `EtcdBackupRPOUnknown`, fires when it has been silent for 90 minutes. A `promtool` test replays this incident | Platform Engineering | Done in this change ([CHG-2026-12-05-rpo-unknown](../changes/CHG-2026-12-05-rpo-unknown.md)); live after the monitoring play is run |
| 2 | Correct the assurance table row on RPO monitoring | Platform Engineering | Done in this change |
| 3 | The alert review also counts "actionable pages that got an action", so ignored pages show up within two weeks | Platform Engineering | Done in this change ([procedure](../monitoring/alert-review.md)) |
| 4 | Make the collector unable to hang silently: bound each pass with `timeout`, and exit non-zero so Docker restarts it | Platform Engineering | Open: needs to know where it hung. Revisit if `EtcdBackupRPOUnknown` fires. Action 5 supports the hang theory: a container restart cleared it, and a suspend and resume did not |
| 5 | The platform owner says what was done around 11-28 02:20 UTC, if they recall it | Platform owner | **Done 2026-12-05.** The owner recalled suspending the host several times that day. The data shows the restart was not a suspend: the host slept from 20:18 to 00:01 UTC with the collector still frozen afterwards. At 02:06 UTC the monitoring stack was restarted to apply the Vault alerts, and the collector came back at 02:08 |

## Evidence

- Prometheus range queries, 2026-11-24 to 2026-11-28:
  `etcd_backup_collector_last_run_timestamp_seconds`,
  `etcd_backup:newest_snapshot_age_seconds`, `etcd_backup_snapshots`,
  `etcd_backup_last_run_success`, `ALERTS{alertname="EtcdBackupRPOAtRisk"}`.
- `docker inspect kif-monitoring-etcd-backup-collector-1`: restart count 0,
  started 2026-12-05T05:44:32Z, policy `unless-stopped`.
- `ansible/roles/etcd-backup/templates/etcd-backup.sh.j2` refuses to write
  when the NFS store is not mounted (since 2026-11-20). That makes "backups
  wrote locally" unlikely.
