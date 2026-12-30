# CHG-2026-12-28: tickets get their own ntfy topic

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [Alert review 2026-12-23](../monitoring/alert-reviews/2026-12-23.md) (Finding 1, proposal 7); [ADR-006](../decisions/ADR-006-alerting-policy.md); [CHG-2026-12-07-dead-mans-switch-healthchecks](CHG-2026-12-07-dead-mans-switch-healthchecks.md) (also publishes to the page topic); [CHG-2026-12-08-credentials-never-in-automation](CHG-2026-12-08-credentials-never-in-automation.md) |
| Configuration items | Role `monitoring` (ntfy tasks); two files in the host's secrets directory (`ntfy-ticket-topic`, new; `ntfy-ticket-url`, new content); `scripts/alerting/verify-delivery.sh`; the owner's phone (one new subscription) |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo), then the phone |
| Risk | **Low.** The monitoring stack restarts once. The page path does not change: same topic, same URL. Until the phone subscribes to the new topic, tickets reach nobody; pages still do |
| Error budget at approval | By the records **Exhausted** until at least 2026-12-31 ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)). Prometheus's figure is not valid before 2027-01-07. Allowed under freeze exception 3: host monitoring, off the API path, undone by reverting |
| Requested by | Platform owner, 2026-12-28; prepared by Claude |
| Status | **Built and tested. Not applied.** Owner steps below |

## Justification

`NodeDiskSpaceCritical` paged from 2026-12-19 to 12-22 and nobody acted for
four days, although delivery worked. Pages and tickets share one topic and
look alike on the phone: both are titled `🚨 Alert:`, and only the priority
differs. The review calls this a likely contributing factor, not a proven
cause. This change removes the factor; it does not prove the page would have
been answered.

## Design

| Option | Decision |
|---|---|
| **New topic for tickets; pages keep the current one** | **Chosen.** healthchecks.io and the GitHub checker's `KIF_PAGE_URL` secret already hold the current topic, and both send only pages, so neither changes. A mistake here loses tickets, not pages |
| New topic for pages | Rejected: two outside services to update, and a missed one would send the dead man's switch to a topic nobody reads |
| One topic, different title or tag | Rejected: the phone sets sound and Do Not Disturb by topic, so tickets would still arrive in the page stream |

One shell command generates the topic and writes both files, and prints only
`changed` or `unchanged`, so the topic never enters an Ansible variable
(architecture principle 2). `verify-delivery.sh` now reads the URLs
Alertmanager uses, and fails if an alert reaches the wrong topic or if both
severities share one.

## Not covered

- **False pages.** The dead man's switch does not pause before the host
  sleeps, so it may page during a normal sleep. That noise would land on the
  page topic. It needs its own change.
- Acknowledgement and escalation: ntfy has neither (ADR-006).

## Implementation (owner)

After the merge, from a checkout pulled past it:

```bash
git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

The run must end with `failed=0` and `changed` above 0. Then show the new
topic in your own terminal (not in a chat or a recording) and subscribe to it
in the ntfy app:

```bash
echo "kif-ticket-$(cat ~/.local/share/kubernetes-in-finance/monitoring/secrets/ntfy-ticket-topic)"
```

In the app, name the two subscriptions `KIF PAGE` and `KIF tickets`, and let
only the first override Do Not Disturb.

## Test plan

| # | Test | Pass when |
|---|---|---|
| N1 | CI, including `test_tickets_have_their_own_ntfy_topic` (runs the task's script: separate topics, page URL untouched, second run `unchanged`, topic never printed) | CI green |
| N2 | After the play: `scripts/alerting/verify-delivery.sh ticket` | `reached the ticket topic, and not the page topic`; it shows on the phone under `KIF tickets` |
| N3 | `scripts/alerting/verify-delivery.sh page` | `reached the page topic, and not the ticket topic`; it shows on the phone under `KIF PAGE`, as urgent |
| N4 | Run playbook 13 again | The ntfy tasks report no change, so the phone's subscription stays valid |

## Backout

Revert and re-run playbook 13: tickets return to the page topic. Then delete
`secrets/ntfy-ticket-topic` and the phone subscription.
