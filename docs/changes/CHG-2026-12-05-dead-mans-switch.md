# CHG-2026-12-05: external dead man's switch for the alerting path

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied. It splits the dead man's switch out of
[CHG-2026-11-29](CHG-2026-11-29-vault-auto-unseal.md), as that record
allows, and **changes its design**. The design change is explained below.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [CHG-2026-11-29](CHG-2026-11-29-vault-auto-unseal.md) (the original design, deferred); [alert review 2026-12-05](../monitoring/alert-reviews/2026-12-05.md) ("what should have alerted"); [ADR-006](../decisions/ADR-006-alerting-policy.md); [ADR-005](../decisions/ADR-005-github-actions-orchestration.md) |
| Configuration items | Host Prometheus (`rules/alerting-pipeline.yml`: `Watchdog`); host Alertmanager (route and receiver `heartbeat`); role `monitoring` (heartbeat topic, user unit `kif-sleep-announcer`); `.github/workflows/dead-mans-switch.yml`; `scripts/alerting/deadman_check.py`; repository secrets `KIF_HEARTBEAT_URL`, `KIF_PAGE_URL` |
| Implemented by | Ansible `13-monitoring.yml` (no sudo); the workflow runs once merged to `main` |
| Risk | Low. One always-firing alert is added, routed only to a new topic. Alertmanager and Prometheus restart once (about 10 s). The sleep announcer delays suspend by at most 5 s. The new risk is outside the host: the alert topic URL is now also stored in GitHub (see Security) |
| Error budget at approval | **Exhausted**, −97.2 min, 107.3 counted hours (2026-12-05 10:20Z). Allowed under freeze exception 3: host monitoring and a GitHub workflow, off the API path; backout is one step (disable the workflow) |
| Requested by | Platform owner, 2026-12-05 ("do all 4": priority 3, the external dead man's switch); prepared by Claude |
| Status | **Implemented 2026-12-05 20:07–20:59 UTC** by the platform owner (play, secrets, T5). The page and resolve paths work. Scheduled runs started 2026-12-06 02:50Z, but only every 6 to 8.5 hours (see the outcome at the end), so healthchecks.io becomes the primary checker in [CHG-2026-12-07](CHG-2026-12-07-dead-mans-switch-healthchecks.md) and this workflow the backstop. T6 (a real suspend) is pending |

## Justification

Nothing outside the lab host notices if Prometheus, Alertmanager, the host
or its network dies. `AlertmanagerDown` fired twice in the last 14 days
(17 minutes in all) and could not be delivered, because the thing that
delivers it was down. The [assurance table](../assurance/PLATFORM_ASSURANCE.md)
lists "Detecting that monitoring itself has failed" as Designed only.

## Design, and how it differs from CHG-2026-11-29

CHG-2026-11-29 chose healthchecks.io and left two decisions open: whether a
free heartbeat service is acceptable, and how to handle the host's nightly
suspend. That design would have paged every night: a sleeping host sends no
heartbeat. This change uses only services the project already relies on,
and handles suspend:

| | CHG-2026-11-29 (deferred) | This change |
|---|---|---|
| Heartbeat sender | `Watchdog` → Alertmanager → healthchecks.io | `Watchdog` → Alertmanager → a private ntfy topic, every 15 minutes |
| Checker | healthchecks.io | A scheduled GitHub Actions workflow, every 10 minutes |
| Notifies | To be decided | The ntfy topic every alert already uses, at urgent priority |
| New account or vendor | healthchecks.io | None: ntfy (ADR-006) and GitHub Actions (ADR-005) are already in use |
| Host suspend | Not handled (would page nightly) | `kif-sleep-announcer` publishes `suspend` before sleep or shutdown and `resume` on wake, using a logind delay lock (no root). An announced sleep is not paged |

**Decision logic** (`deadman_check.py`, unit-tested): the newest message in
the topic's 12-hour ntfy cache decides.

- `suspend`: asleep, no page.
- Anything else, at most 45 minutes old: alive.
- Older: page.
- Nothing cached: still asleep if that was the last state. Otherwise page,
  because the host went silent without saying it would sleep.

It pages once, repeats every 4 hours, and says "resolved" when the
heartbeat returns. State is carried between runs in the Actions cache.

**What it pages for:** a host that dies or is reset without a clean
shutdown, Prometheus or Alertmanager down, the host's network down, or
heartbeats failing to reach ntfy. It also catches a host that wakes and
whose alerting does not come back.

**What it does not page for:** a clean suspend or shutdown. A clean
shutdown is a decision someone made. This matches the error budget policy,
where sleep is not an outage.

## Detection time, and the limits

- Grace of 45 minutes, plus a check every 10 minutes, plus GitHub's
  scheduling delay. Expect a page **45 to 60 minutes** after the last
  heartbeat, longer if GitHub delays runs. A tighter grace would need more
  frequent heartbeats.
- Heartbeats are kept to 4 an hour, which is 96 a day at most. That stays
  well under ntfy.sh's limits for anonymous use. The host's real alerts
  share the same public IP allowance.
- GitHub may delay or drop scheduled runs, and it disables schedules in a
  public repository after 60 days without activity. If the checker itself
  breaks (ntfy unreadable), the run fails, and GitHub emails the owner.
  That is a second channel, but not a guaranteed one.
- If the GitHub-hosted checker and ntfy.sh fail together, nothing pages.
  Both are external best-effort services. This is a lab-grade switch, not a
  paging service with escalation.

## Security

- The heartbeat topic is new, random (`kif-hb-` plus 24 characters), and
  carries nothing but heartbeats and sleep and wake markers.
- The alert topic URL, which works like a credential (anyone who knows it
  can push to the owner's phone), is now **also a GitHub Actions secret**
  of a public repository. Secrets are not exposed to pull requests from
  forks, and only the scheduled workflow on `main` uses them. To undo:
  `gh secret delete KIF_PAGE_URL`, and rotate the topic (delete
  `secrets/ntfy-topic`, re-run the play, re-subscribe the phone).

## Implementation

1. `Watchdog` (`vector(1)`, severity `heartbeat`). Routed first, by name,
   to receiver `heartbeat` (`repeat_interval: 15m`, `send_resolved:
   false`), never to a person.
2. Role `monitoring`: generates the heartbeat topic and writes
   `heartbeat-url` (for Alertmanager, `priority=min&tags=heartbeat`) and
   `heartbeat-topic-url` (for the announcer). It mounts the former into
   Alertmanager and installs and starts `kif-sleep-announcer.service` as a
   user unit.
3. Repository secrets `KIF_HEARTBEAT_URL` and `KIF_PAGE_URL`, set from the
   host's secrets directory with `gh secret set` (never printed).
   Until both are set, the workflow passes with a warning ("not
   configured") instead of failing every 10 minutes.
4. `.github/workflows/dead-mans-switch.yml`: every 10 minutes from :03 (`3-59/10 * * * *`; `*/10` until 2026-12-05) and manual
   dispatch.

## Test plan

| # | Test | Pass when |
|---|---|---|
| T1 | `promtool`: `Watchdog` fires with no input; `amtool`: it routes to `heartbeat` only | CI green |
| T2 | `pytest tests/test_dead_mans_switch.py`: fresh, stale, repeat, announced suspend, a sleep longer than the cache, silence without a suspend, resume, resolve, first run | CI green |
| T3 | After the play: heartbeats arrive on the topic every 15 minutes, tagged `heartbeat`; the announcer has published `resume` | Read the topic |
| T4 | The checker, run by hand against the live topic | `ok` |
| T5 (E4 of CHG-2026-11-29) | After merge: `docker stop kif-monitoring-alertmanager-1`, wait, and dispatch the workflow | Page within about 60 minutes of the last heartbeat; "resolved" after `docker start` |
| T6 | A real suspend and wake | `suspend`, then `resume`, on the topic; no page overnight |

## Rollback

Disable the workflow (`gh workflow disable "Dead man's switch"`). To remove
it all, revert the merge, re-run `13-monitoring.yml`, run
`systemctl --user disable --now kif-sleep-announcer`, and delete the two
secrets.

## Implementation record

### Before merge, 2026-12-05 (no change to the live platform)

Run against a throwaway ntfy topic (`kif-hb-test-…`), from the host:

| Check | Result |
|---|---|
| An Alertmanager webhook payload for `Watchdog`, posted with `?template=alertmanager&priority=min&tags=heartbeat` | HTTP 200; the topic holds it with tags `["heartbeat"]` |
| `sleep-announcer.py`, run for 6 s as the user | `systemd-inhibit --list` shows `kif-sleep-announcer … shutdown:sleep … delay`: the lock works without root. It published `resume` (`announcer started`) |
| `deadman_check.py` against that topic | `ok: heartbeat 0 min ago` |
| The same, after 61 s, with a 0.5-minute grace | `alert: … sent page`; the page topic received priority 5, title "Dead man's switch", tag `skull` |
| Run again | `alert` with no second page (no repeat within 4 h) |
| Run with the normal 45-minute grace | `ok: … sent resolved`; the page topic received "Dead man's switch: resolved", priority 3 |

Not yet verified: a real suspend and wake (T6), the workflow on GitHub
(cache, secrets, schedule), and T5.

### After merge (operator)

1. `ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml`
   (no sudo). Then T3: heartbeats on the topic every 15 minutes, and
   `systemctl --user status kif-sleep-announcer`.
2. Secrets, from the host's secrets directory, never printed:

   ```bash
   S=~/.local/share/kubernetes-in-finance/monitoring/secrets
   sed 's/?.*//' "$S/heartbeat-url" | tr -d '\n' | gh secret set KIF_HEARTBEAT_URL
   sed 's/?.*//' "$S/ntfy-page-url" | tr -d '\n' | gh secret set KIF_PAGE_URL
   ```

3. `gh workflow run "Dead man's switch"`, then T5: `docker stop
   kif-monitoring-alertmanager-1`, wait for the page (about 45–60 minutes),
   `docker start` it, and wait for the resolve.

### After merge, 2026-12-05 (results)

| Step or test | UTC | Result |
|---|---|---|
| `13-monitoring.yml`, by the owner | 20:07 | Prometheus and Alertmanager restarted 20:06:59. `Watchdog` firing, routed only to `heartbeat`; webhook deliveries with no failures; `kif-sleep-announcer` active (T3) |
| Secrets `KIF_HEARTBEAT_URL`, `KIF_PAGE_URL`, by the owner | before 20:08 | Set; never printed |
| Dispatch (T4) | 20:08 | `ok: heartbeat 1 min ago` |
| T5: `docker stop kif-monitoring-alertmanager-1` | 20:12:41 | Last heartbeat about 20:07 |
| T5: dispatch | 20:56 | `alert: no heartbeat for 49 min (grace 45); sent page`. **The owner's phone received the page** |
| T5: `docker start`, then dispatch | 20:58 | Heartbeat within seconds of the start; `ok: heartbeat 0 min ago; sent resolved` |
| Schedule (`*/10 * * * *`) | 19:58 to 21:00 | **No scheduled run.** The workflow is active and on the default branch (`development`, synced with `main`). production-debug's weekly schedule does run, so scheduling works for this account. GitHub can be slow to start a new workflow's schedule; this is watched, and the result added here |

Before the secrets were set, a dispatch at 19:58 passed with the warning
"not configured", as intended, instead of failing every 10 minutes.

Follow-up, 2026-12-05 21:45 UTC: still no scheduled run after 1h45m, with
Actions enabled, the workflow active and the same file on `development` and
`main`. The cron moved off the top of the hour (`3-59/10`), which GitHub
warns is when scheduled runs are delayed or dropped; the edit also makes
GitHub register the schedule again.

Done when `gh run list --workflow dead-mans-switch.yml` shows runs with
event `schedule`. **If none appear by 2026-12-06 22:00 UTC** (a day after the
change reached `development`), GitHub's scheduler is not a dependable
checker for this account. The switch then needs another checker (for
example the original healthchecks.io design, CHG-2026-11-29), and the choice
goes back to the platform owner. Until then the switch runs only when
dispatched.

Outcome, 2026-12-07 02:25 UTC: scheduled runs did start (first at
12-06 02:50), but only every 6 to 8.5 hours (12-06 02:50, 11:20, 19:27;
12-07 01:28), not every 10 minutes. A dead host could go about 9 hours
unpaged. The owner chose healthchecks.io as the primary checker:
[CHG-2026-12-07-dead-mans-switch-healthchecks](CHG-2026-12-07-dead-mans-switch-healthchecks.md).
This workflow stays as a slow backstop until that change retires it.
