# CHG-2026-12-08: alerts before Kubernetes certificates expire

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [ADR-006](../decisions/ADR-006-alerting-policy.md) (three new inventory rows); README, "Cluster administrator identity" |
| Configuration items | `monitoring/collectors/cert-expiry-metrics.py` (new); role `monitoring` (user timer `kif-cert-expiry`); `monitoring/prometheus/rules/certificates.yml` and its promtool tests (new); [certificate renewal runbook](../runbooks/certificate-renewal.md) (new); CI promtool step; `tests/test_cert_expiry.py` (new) |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo on the host; the collector uses the existing Ansible SSH key and `sudo -n` on the control planes, read-only) |
| Risk | **Low.** Prometheus restarts once (about 10 s). On each control plane, every 6 hours: one SSH login that runs `openssl` on certificate files and prints dates. Nothing on the cluster changes. The risk is a false page; see Expected effect |
| Error budget at approval | **Exhausted**, −102.4 min (2026-12-08 19:28Z). Allowed under freeze exception 3: host monitoring, off the API path, and read-only on the control planes. Undone in one step: see Backout |
| Requested by | Platform owner, 2026-12-08 ("How do I track the credential expiry dates so I don't miss them?", then "Yes please build this now"); prepared by Claude |
| Status | **Applied 2026-12-08** (playbook 13, 20:00Z). E1 to E4 passed; see Results |

## Justification

Only Vault's certificate was watched (`VaultCertificateExpiringSoon`).
Nothing watched the Kubernetes ones, and the lab's only record of when they
expire was a calendar reminder. Read on 2026-12-08:

| Certificates | Expire |
|---|---|
| kubeadm's API server, etcd and front-proxy certificates; `controller-manager.conf`, `scheduler.conf`, `super-admin.conf` (all three control planes) | 2027-11-29 |
| `admin.conf` on each control plane; the host kubeconfig | 2027-12-08 |
| Cluster, etcd and front-proxy CAs | 2036-11-01 |

When the kubeadm certificates expire, the control plane stops: the API
server cannot reach etcd, and etcd members cannot reach each other. That is
an outage, and repairing an expired control plane is harder than renewing
one that still works. The host sleeps often, so a reminder that depends on
the lab being up needs its own staleness alert.

## Design

- **Collector.** `cert-expiry-metrics.py`, run by the `kif-cert-expiry` user
  timer every 6 hours (`Persistent=true`: a run missed while the host slept
  happens soon after waking), writes `cert_expiry.prom` to the textfile
  directory:
  - `kif_certificate_expiry_timestamp_seconds{host, cert}`: the host
    kubeconfig's client certificate (read locally), and on each control plane
    every `pki/*.crt`, `pki/etcd/*.crt` and the client certificate embedded
    in each `/etc/kubernetes/*.conf` (over SSH with `sudo -n`);
  - `kif_certificate_check_success_timestamp_seconds{host}`: when each host
    was last read; 0 if never.
- **Nothing secret leaves a node or reaches the output.** The remote script
  prints only `<epoch> <path>` lines, and the collector rejects any other
  line. It decodes certificates, which are public, and never opens a key.
  Locally only `client-certificate-data` is read from the kubeconfig. No
  credential enters an Ansible variable (ARCHITECTURE_PRINCIPLES principle 2):
  the unit is templated with host names, addresses and the key's path.
- **A failure keeps what is known.** An unreachable host keeps its last dates
  and its last success time, so the expiry alerts still hold while it is
  repaired. An unreadable certificate fails the host rather than report a
  date: an empty date would otherwise read as "expires today".
- **Alerts** (ADR-006 rows added):

  | Alert | When | Severity |
  |---|---|---|
  | `CertificateExpiringSoon` | Under 30 days left | ticket |
  | `CertificateExpiryImminent` | Under 7 days left | page |
  | `CertificateExpiryUnknown` | A host not read for 2 days, or no data | ticket |

  The page meets ADR-006 rule 2 (unrecoverable state imminent): the outage
  is certain at expiry, and the page comes only after three weeks of an
  unanswered ticket.

**Not covered.** The alerts need the lab running. If the host is off for
most of a month, nothing fires, so the owner keeps calendar reminders as
well: 2027-10-15 (kubeadm certificates) and 2027-11-08 (admin
kubeconfigs). Kubelet client certificates rotate themselves and are not
watched. Renewing the kubeadm certificates (the runbook) is a separate
change on the API path and has not yet been rehearsed.

## Implementation (owner)

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

The run must end with `failed=0`. It enables the timer and reads the dates
once.

## Test plan

| # | Test | Pass when |
|---|---|---|
| E1 | CI: `certificates.test.yml` (40 days quiet, 20 days ticket, 5 days ticket and page; no read for 2 days tickets an hour later; no data at all tickets). `test_cert_expiry.py`: the remote script against real openssl certificates prints only dates and names, never the key; an unreadable certificate fails the host; any other line is rejected; an unreachable host keeps its dates and success time; the units and role are wired. Mutation: removing the empty-date guard, or dropping the kept dates, fails a test | CI green |
| E2 | The collector against the lab while preparing (no SSH agent, as under systemd) | Done 2026-12-08: 45 series (41 certificates, 4 success times), 4 hosts read, dates as in Justification |
| E3 | Playbook 13 on the host | `failed=0`; `systemctl --user list-timers kif-cert-expiry.timer` shows the next run |
| E4 | `kif_certificate_check_success_timestamp_seconds` in Prometheus | 4 series, each within the last 6 hours; no certificate alert firing |

## Expected effect

No alert fires now: the soonest expiry is 2027-11-29, which is 356 days
away. The first ticket is due around 2027-10-30.

## Backout

```bash
systemctl --user disable --now kif-cert-expiry.timer
```

Then revert this change and re-run playbook 13.

## Results (2026-12-08)

| # | Result |
|---|---|
| E1 | CI green on #70 |
| E2 | As above |
| E3 | Playbook 13 `failed=0`. The timer is enabled (next run 23:23Z); the first run finished with status 0 in 4 s, and its journal holds only the start and finish lines |
| E4 | 4 hosts read at 20:00:22Z; 41 expiry series; soonest expiry 356 days away. `cert_expiry.prom` is `0644` and contains no certificate or key text. All three rules loaded `ok`. 18 scrape targets up, none down. Firing: only `ApiAvailabilityBudgetExhausted` and `Watchdog` |

`CertificateExpiryUnknown` showed `pending` for about a minute after
Prometheus restarted, before the first scrape of the new file (`absent()`).
It cleared on the next evaluation; the rule's `for: 1h` is what keeps a
restart from raising a ticket.
