# CHG-2026-12-08: credentials never pass through automation variables

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (security hardening) |
| Related records | [CHG-2026-12-07-prometheus-scrape-identity](CHG-2026-12-07-prometheus-scrape-identity.md); [CHG-2026-12-07-credential-output-audit](CHG-2026-12-07-credential-output-audit.md) |
| Configuration items | [ARCHITECTURE_PRINCIPLES.md](../../ARCHITECTURE_PRINCIPLES.md) principle 2; role `monitoring` (cluster CA and Prometheus token tasks); `tests/test_prometheus_scrape_identity.py`, `tests/test_no_secret_output.py` |
| Implemented by | The platform owner: `13-monitoring.yml` (no sudo) |
| Risk | **Low.** Same files with the same content and modes; only how Ansible produces them changes. A repeat run reports them unchanged |
| Error budget at approval | **Exhausted** (2026-12-08). Allowed under freeze exception 2 (security fix) and exception 3 (host monitoring, off the API path) |
| Requested by | Platform owner, 2026-12-08; prepared by Claude |
| Status | **Built and tested in CI. Not applied.** Owner step below |

## Justification

The audit in CHG-2026-12-07-credential-output-audit made `no_log` mandatory
wherever a credential is held. That is the fallback, not the design: it
depends on every future task remembering it. The design rule, now
principle 2, is that a credential does not enter an automation variable at
all.

Two places in the monitoring role still put one there:

| Task | What it held | Now |
|---|---|---|
| "Read the cluster kubeconfig" (`slurp`) | The whole admin kubeconfig, client key included, to extract the public CA | `kubectl config view --raw --minify -o jsonpath=...certificate-authority-data` selects the CA only; the key never leaves the file |
| "Read the Prometheus scrape token", then a `copy` of it | The scrape token | One shell task: `kubectl get secret ... \| base64 -d` writes a temporary file (`umask 077`), which replaces the token file only if it differs. Ansible sees `changed` or `unchanged`, nothing else, and needs no `no_log` |

## Still held in a variable (with `no_log`), recorded

| Where | Value | Why it stays, or the follow-up |
|---|---|---|
| Playbooks 07, 08, `08-replace-worker`, `prepare-join-credentials` | kubeadm bootstrap token, certificate key | Must cross from a control plane to the joining node; short-lived (token TTL; the uploaded certificates expire after 2 hours). Accepted, rule 3 |
| Role `monitoring` | Grafana password, ntfy topic, heartbeat topic (`password` lookup) | Follow-up: generate them in one command that writes the files directly |
| Role `monitoring` | healthchecks.io ping URL (`slurp` for the format check) | Follow-up: check the format inside a command that prints only pass or fail |
| Role `vault-kubernetes-prereqs` | TokenReview JWT, read only to wait for it to be populated | Follow-up: wait on its length, not its value |

## Implementation (owner)

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/13-monitoring.yml
```

The CA and token tasks should report `ok` (unchanged), and the run must end
with `failed=0`.

## Test plan

| # | Test | Pass when |
|---|---|---|
| P1 | CI: `test_prometheus_scrape_identity.py` (no task slurps the kubeconfig; the only `config view` selects the CA; the token is written by the shell task and never registered). `test_no_secret_output.py` (the token task is a reviewed exception, checked to keep its shape). Mutation: making the task print the token fails the tests | CI green |
| P2 | The four tasks run twice against a stand-in `kubectl` with a sample CA and token, at `-v` | First run `changed`, second run `ok`; token file `0644` with the sample token; no temporary file left; the token, raw or base64, absent from the output (done while preparing) |
| P3 | Playbook 13 on the host | `failed=0`; CA and token tasks `ok`; every scrape target up |

## Backout

Revert and re-run playbook 13.
