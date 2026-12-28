# CHG-2026-12-07: dead man's switch on healthchecks.io

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [CHG-2026-12-05-dead-mans-switch](CHG-2026-12-05-dead-mans-switch.md) (the GitHub Actions checker; its fallback rule handed this choice to the owner); [CHG-2026-11-29](CHG-2026-11-29-vault-auto-unseal.md) (the original healthchecks.io design); [ADR-006](../decisions/ADR-006-alerting-policy.md) |
| Configuration items | Host Alertmanager (receiver `heartbeat`: a second webhook); role `monitoring` (two new secret files, Alertmanager mount, `kif-sleep-announcer` arguments); `monitoring/heartbeat/sleep-announcer.py`; healthchecks.io: one project, one check, its notifications |
| Implemented by | The platform owner: the healthchecks.io account and check by hand, then `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Alertmanager and Prometheus restart once (about 10 s). Nothing on the cluster's or the API's path changes. A new vendor holds a read-write API key for a project that contains only this check, and the alert topic URL (see Security) |
| Error budget at approval | **Exhausted**, −96.5 min (2026-12-07 02:25Z). Allowed under freeze exception 3: host monitoring, off the API path; undone in one step (pause the check, then revert) |
| Requested by | Platform owner, 2026-12-07 ("go with option b"); prepared by Claude |
| Status | **Applied 2026-12-07** by the owner. H1, H3 and H4 passed. **H5 failed: the check is not paused before sleep** (Results). H2 not recorded |

## Justification

The GitHub Actions checker of [CHG-2026-12-05](CHG-2026-12-05-dead-mans-switch.md)
was designed to run every 10 minutes. Its fallback rule was "if no scheduled
run by 2026-12-06 22:00 UTC, the owner picks another checker". Scheduled
runs did appear, but GitHub throttles them heavily:

| Scheduled runs (UTC) | Gap |
|---|---|
| 12-06 02:50 | |
| 12-06 11:20 | 8.5 h |
| 12-06 19:27 | 8.1 h |
| 12-07 01:28 | 6.0 h |

With these gaps, a dead host could go up to about 9 hours without a page,
against the 45 to 60 minutes the design claimed. The owner chose option (b):
a heartbeat service whose whole job is to notice silence.

## Design

| | Before (CHG-2026-12-05) | This change |
|---|---|---|
| Heartbeat sender | `Watchdog` → Alertmanager → ntfy heartbeat topic, every 15 min | Unchanged, **plus** the same heartbeat to the healthchecks.io ping URL |
| Checker | GitHub Actions, every 6 to 8.5 hours in practice | **healthchecks.io** (primary). The GitHub checker stays as a backstop until this one is proven (see Retiring the GitHub checker) |
| Notifies | ntfy alert topic, urgent | healthchecks.io → the same ntfy alert topic, plus email to the account |
| Host suspend | `suspend` and `resume` messages on the ntfy topic | Also: **pause** the check before sleep (Management API), **ping** it on wake, which un-pauses it |
| Expected detection | 45–60 min after the last heartbeat, plus GitHub's delay (hours) | **35 minutes** after the last heartbeat (period 15 + grace 20), so **20 to 36 minutes** after the failure |

**The check** (created by the owner, step 1): period 15 minutes, grace 20
minutes, `manual_resume` **off**. Alertmanager pings every 15 to 16 minutes
(`repeat_interval: 15m` on a 1-minute `group_interval`), so the grace covers
one late ping.

**Why `manual_resume` stays off.** With it on, pings are ignored while
paused, and only an API call resumes the check. If that call failed on wake
(the network is often not up for a few seconds), the check would stay
paused for good, and the switch would be off without anyone knowing. With it
off, any ping un-pauses the check, so the next Alertmanager heartbeat repairs
a failed wake call within 16 minutes. The cost is a small race, below.

**The sleep announcer** now tells both checkers. On sleep or shutdown it
pauses the check and posts `suspend` to ntfy, in parallel, within logind's
5-second delay lock (4-second timeout each). On wake, and when it starts, it
pings the check and posts `resume`, retrying what failed every 10 seconds
for up to 2 minutes while the network comes up. Secrets are read from files
on every event and never logged (tested).

**What it pages for**, as before: the host dead or reset without a clean
shutdown, Prometheus or Alertmanager down, the host's network down, and a
host that wakes and whose alerting doesn't come back (the wake ping
un-pauses the check; if Alertmanager never pings after it, the check goes
down 35 minutes later).

**What it does not page for:** a clean suspend or shutdown, as before.

## Limits

- **The race.** If an Alertmanager heartbeat lands in the seconds between
  the pause and the actual sleep, it un-pauses the check, and the sleeping
  host is paged about 35 minutes later. Heartbeats are 15 minutes apart and
  the window is under 5 seconds, so about 1 night in 200. Such a page is
  false but harmless. It is recorded here so that it is not mistaken for a
  real failure.
- **A failed pause** (no network at the moment of suspend) gives the same
  false page. The announcer logs it (`suspend -> healthchecks pause: failed`).
- healthchecks.io is a free external service (Hobbyist plan: 20 checks). Its
  own outage silences the switch. The GitHub backstop covers that, slowly,
  until it is retired.
- Notifications reach the phone through ntfy.sh, as every other page does.
  Email is the second channel.

## Security

- **The ping URL** works like a credential: anyone who has it can keep the
  check alive and hide a real failure. It is stored only in the host's
  secrets directory (`healthchecks-ping-url`, mode 0644 so the Alertmanager
  container can read it; the directory is 0700), never in the repository.
- **The API key** is read-write, because pausing needs it. It belongs to a
  healthchecks.io project that holds **only this check**, so a leaked key
  can affect only this check. Stored as `healthchecks-api-key`, mode 0600,
  read only by the announcer.
- **The alert topic URL** is now also held by healthchecks.io, in its ntfy
  integration. It is already held by GitHub (CHG-2026-12-05). Rotating the
  topic means updating both.
- To undo the vendor: delete the project in healthchecks.io (this
  invalidates the URL and the key), then revert this change.

## Implementation (owner)

**1. healthchecks.io** (web dashboard):

1. Create an account, then a **new project** named `kif-lab` holding only
   this check.
2. In it, add a check: name `kif-host-alerting`, schedule **Simple**,
   period **15 minutes**, grace **20 minutes**. In the check's settings
   keep "manual resume" off (the default).
3. Integrations: add **ntfy** with the server `https://ntfy.sh` and the
   alert topic: the part of
   `~/.local/share/kubernetes-in-finance/monitoring/secrets/ntfy-page-url`
   between `ntfy.sh/` and `?` (it starts `kif-`). Set "down" to the highest priority. Keep **email**
   on. Enable both for the check. If the ntfy integration is not offered,
   use a **webhook** to the page URL in `secrets/ntfy-page-url` instead, and
   note it here.
4. Project settings → API keys: create a **read-write** key.

**2. Secret files** (never printed, never in the repository):

```bash
S=~/.local/share/kubernetes-in-finance/monitoring/secrets
(umask 077; read -rsp 'Ping URL: ' u; echo; printf '%s\n' "$u" > "$S/healthchecks-ping-url")
(umask 077; read -rsp 'API key: ' k; echo; printf '%s\n' "$k" > "$S/healthchecks-api-key")
```

The play refuses to run without them, and checks that the ping URL has the
form `https://hc-ping.com/<uuid>`.

**3. Apply:** `ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml`.
Within about 16 minutes the check turns green ("up").

## Test plan

| # | Test | Pass when |
|---|---|---|
| H1 | CI: amtool config and routes; `pytest tests/test_dead_mans_switch.py` (Watchdog to both webhooks and no person; announcer pauses on sleep, pings on wake, retries only what failed, never logs a secret, stays inside logind's 5 s) | CI green |
| H2 | After step 3: the check receives pings every 15 to 16 minutes | The check's log in healthchecks.io |
| H3 | `journalctl --user -u kif-sleep-announcer -n 5` after the play | `resume -> ntfy: ok` and `resume -> healthchecks ping: ok` |
| H4 | `docker stop kif-monitoring-alertmanager-1`, wait | The phone is paged by healthchecks.io within about 36 minutes of the last ping, and email arrives. `docker start` it: a "back up" notification |
| H5 | A real suspend across at least one hour, and wake | The journal shows `suspend -> healthchecks pause: ok`; the check shows paused overnight and up after waking; **no page** |
| H6 | A real power-off without shutdown is not tested on purpose; H4 covers the same silence | |

## Results (recorded 2026-12-28)

| # | Result |
|---|---|
| H1 | CI green on #60 |
| H2 | **Not recorded.** Needs the check's log in healthchecks.io (owner) |
| H3 | **Pass**, 12-07; and again on every wake since |
| H4 | **Pass**, 12-07. Alertmanager stopped 18:10:45Z; the check went down and paged at 18:41:57Z, 35 minutes after the last ping. Email and the "back up" notification arrived |
| H5 | **Fail.** From 12-07 to 12-28 the host suspended 33 times, and the pause failed **33 of 33** times, as did the `suspend` message to ntfy. The only pause that worked was before a reboot (12-27 17:45Z). The `resume` calls work |

**Why H5 fails.** The announcer acts on logind's `PrepareForSleep` signal,
and so does NetworkManager. On 12-23 at 17:24:11 EST logind announced the
suspend, and within the same second NetworkManager was `ASLEEP` and Wi-Fi
was down. The delay lock holds the sleep back, not the network. The calls
end in `Network is unreachable`, a failed name lookup or a TLS timeout. The
tests use a fake opener, so they could not show it.

**Consequence.** An unpaused check goes down about 35 minutes into each
longer sleep, so this design should have been sending a false page then.
Limits lists a failed pause as an occasional cause of a false page; here it
is the normal case. **Whether those pages reached the phone is not
confirmed:** ntfy keeps messages for 12 hours, and none from
healthchecks.io was in that window on 12-28. The check's event log settles
it. The announcer logged each failure; no alert watches that log.

**Open.** Pause the check before the network goes down (a separate change),
then repeat H5. The 14 days below have not started.

## Retiring the GitHub checker

Not in this change. When H4 and H5 have passed and 14 days have gone by
without a false page (other than the race above), a separate change
removes the GitHub workflow, `deadman_check.py`, the ntfy heartbeat route
and its two repository secrets. Until then, both checkers run. The GitHub
one rarely runs, so it costs nothing, and it still covers an outage of
healthchecks.io.

## Backout

Pause the check in healthchecks.io (one step: it stops paging). To remove it
all, revert this change and re-run `13-monitoring.yml`, delete the two
secret files, and delete the healthchecks.io project.
