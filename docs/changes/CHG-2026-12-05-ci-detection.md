# CHG-2026-12-05: detect failing CI builds

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | production-debug field report [2026-12-05: the first timed rehearsal](https://github.com/ManuJacks/production-debug/blob/main/docs/field-reports/2026-12-05-timed-rehearsal-first-mttr.md) (action 1); [ADR-006](../decisions/ADR-006-alerting-policy.md) |
| Configuration items | Host Prometheus (`monitoring/prometheus/prometheus.yml`, `rules/ci.yml`) |
| Implemented by | Ansible `13-monitoring.yml` (role `monitoring`, unchanged) |
| Risk | Low. Prometheus and Alertmanager restart once (about 10 s without scrapes). Three ticket alerts and one scrape job are added; nothing is removed or loosened. |
| Error budget at approval | **Exhausted**, −99.1 min, 104.5 counted hours (2026-12-05 05:45Z). Allowed under freeze exception 3: host Prometheus only, off the API path; backout is reverting the rule file and rerunning the play. Recorded retroactively on 2026-12-05 |
| Status | **Implemented 2026-12-05 05:45 UTC**, approved by the operator ("fix the detection gap") |

## Justification

A registry fault broke every Jenkins build on 2026-12-05 and no alert fired
in 10 minutes. `KubeContainerImagePullFailing` needs the same pod in pull
failure for 5 minutes; Jenkins deletes its agent pod when the build aborts,
about a minute after the failed pull. Nothing watched build results. The
rehearsal's MTTR was 10m13s, and 9m03s of it passed before anyone engaged.

## Implementation

1. **Scrape:** job `jenkins`, `http://127.0.0.1:8080/prometheus/`, every
   30 s. The Jenkins Prometheus plugin is already installed, and the
   endpoint is readable without credentials, so no secret is added.
2. **Rules** (`rules/ci.yml`), all tickets:
   - `CIBuildFailing`: a job's latest build failed or was aborted. Fires at
     once, and resolves when a build of that job succeeds. This is the symptom.
   - `KubeShortLivedPodImagePullFailed`: a pod hit `ErrImagePull` or
     `ImagePullBackOff` in the last 10 minutes and no longer exists. This is
     the cause that the 5-minute rule cannot see.
   - `JenkinsMetricsDown`: the scrape has failed for 10 minutes.
3. **Severity:** tickets, per ADR-006. CI being down blocks engineers, but
   production keeps serving. Tickets still notify through ntfy.
4. **Tests:** `monitoring/prometheus/tests/ci.test.yml`, run in CI. It
   includes cases that must not fire: a successful build, a job never built,
   and a pod that still exists.

## Verification and implementation record (2026-12-05, UTC)

| Time | Step |
|---|---|
| 05:45:02 | `13-monitoring.yml`: `ok=24 changed=2 failed=0`. The `jenkins` target is up and the three rules are healthy and inactive |
| 05:46:00 | **Rehearsal repeated:** the same registry-trust fault as at 04:53, injected on both workers |
| 05:46:10 | Build #17 triggered; it was aborted at 05:47:27 and its agent pod deleted |
| 05:48:24 | **`CIBuildFailing` and `KubeShortLivedPodImagePullFailed` firing**, the latter naming the agent pod and container `jnlp` |
| 05:48:56 | The ticket was delivered to ntfy (`group_wait` 30 s), with 0 failed notifications |
| 05:49:08 | production-debug session `SIM-20261205-09` opened; the AI diagnosed, and the operator restored the CA |
| 05:50:05 | Build #18 succeeded: recovered |
| 05:52:24 | `CIBuildFailing` resolved |

| | Before (04:53) | After (05:46) |
|---|---|---|
| Fault to detection | none in 10 minutes | 2m24s |
| Fault to recovered | 11m53s | 4m05s |

The response after the notification was scripted, so its speed is not a
person's. What this change proves is detection: from none to a notification
2m56s after the fault.

## Rollback

Revert the merge and re-run `13-monitoring.yml`. Nothing else depends on
the scrape or the rules.
