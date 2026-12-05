# CHG-2026-12-05: page "RPO unknown", not "RPO breached", when the backup collector is silent

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md) (action 1); [alert review 2026-12-05](../monitoring/alert-reviews/2026-12-05.md) Finding 1; [ADR-006](../decisions/ADR-006-alerting-policy.md) |
| Configuration items | Host Prometheus: `monitoring/prometheus/rules/etcd-backup-rpo.yml` |
| Implemented by | Ansible `13-monitoring.yml` (role `monitoring`, unchanged) |
| Risk | Low. Prometheus reloads its rules. One page's condition is narrowed and one page is added. While the collector is fresh, nothing changes |
| Error budget at approval | **Exhausted**, −97.2 min, 107.3 counted hours (2026-12-05 10:20Z). Allowed under freeze exception 3: host Prometheus rules are off the API path, and backout is one step (revert the rule file, re-run the play) |
| Requested by | Platform owner, 2026-12-05 ("do all 4", the follow-through priorities); prepared by Claude |
| Status | **Implemented 2026-12-05 20:07 UTC** by the platform owner (`13-monitoring.yml`, from `main`) |

## Justification

From 11-25 to 11-28 the etcd backup collector was silent for 70 hours.
`EtcdBackupRPOAtRisk` paged 11 times that the RPO was breached. The age it
measured came from a timestamp the dead collector had frozen. The backups
probably ran throughout. A page should say what is known: here, that the
RPO could not be measured.

## Implementation

1. `EtcdBackupRPOAtRisk` gains `unless on () (time() -
   etcd_backup_collector_last_run_timestamp_seconds > 600)`. It fires only
   when the measurement is fresh.
2. New page `EtcdBackupRPOUnknown`: the collector has been silent for more
   than 90 minutes, for 5 minutes. 90 minutes is the RPO slack the existing
   alert already allows. Before that, `EtcdBackupCollectorStale` (ticket,
   10 minutes) is unchanged.
3. Tests: a `promtool` case replays INC-2026-11-25 (a frozen collector and
   snapshot timestamp). `EtcdBackupRPOAtRisk` stays silent and
   `EtcdBackupRPOUnknown` pages at 2 h, not at 80 min. The existing case
   (a fresh collector, a stale snapshot) still pages `EtcdBackupRPOAtRisk`.
   An `amtool` route test sends the new alert to the page receiver.

Paging is unchanged. A silent collector paged before and pages now. Only the
claim changes.

## Rollback

Revert the commit and re-run `13-monitoring.yml`.

## Implementation record

Applied from `main` after merge, so the live rules match the repository:
`ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml`
(no sudo). Then check that `EtcdBackupRPOUnknown` is loaded and inactive:
`curl -s localhost:9090/api/v1/rules | grep -c EtcdBackupRPOUnknown`.

Result, 2026-12-05: `EtcdBackupRPOUnknown` loaded, health `ok`, inactive.
The collector last reported at 20:58:19 UTC, and the newest snapshot was
54 minutes old, inside the 1-hour RPO.
