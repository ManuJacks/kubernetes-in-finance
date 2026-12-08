# CHG-2026-12-07: no credential in playbook output or logs, enforced repo-wide

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal (security fix) |
| Related records | [CHG-2026-12-07-prometheus-scrape-identity](CHG-2026-12-07-prometheus-scrape-identity.md), which found the first case: a task copying the admin client key without `no_log` |
| Configuration items | `tests/test_no_secret_output.py` (new); `ansible/playbooks/07-join-control-planes.yml`; role `vault-server`; `monitoring/heartbeat/sleep-announcer.py` and its tests |
| Implemented by | Nothing to apply now. Playbooks 07 and 16 change only how they report, and the sleep announcer is installed by the next run of playbook 13 |
| Risk | **Low.** Output and logging only; no behaviour changes |
| Error budget at approval | **Exhausted** (2026-12-07). Allowed under freeze exception 2 (security fix); nothing on the API path is applied |
| Requested by | Platform owner, 2026-12-07 ("audit all items related to it so it doesn't happen again"); prepared by Claude |
| Status | **Built and tested in CI.** |

## Justification

The task fixed in CHG-2026-12-07-prometheus-scrape-identity would have been
caught by a rule that no one had written down: a task that holds a
credential must not print it. That rule was checked for one role only. This
change audits every role, playbook and script that handles a credential, and
makes the rule a CI test for the whole tree.

## Audit

Scope: every task in `ansible/` (roles, handlers and playbooks), the
host scripts that read secret files, the runbooks' commands, and the
permissions of the credential files on the host.

| # | Finding | Exposure | Fix |
|---|---|---|---|
| A1 | `07-join-control-planes.yml`: "Display control-plane join error" printed the join's stderr. The join itself ran with `no_log`, because its command line holds the bootstrap token and the certificate key | kubeadm can repeat either value in an error | Shown with both patterns masked (`<token>`, `<hex>`); tested with sample values |
| A2 | `vault-server`: the Vault TLS certificate **and private key** were copied without `diff: false` | `--check --diff`, which the change records ask for, would print the key | `diff: false` |
| A3 | `sleep-announcer.py`: urllib puts a malformed URL in its error text, and the error went to the journal | A damaged ntfy or healthchecks file would have put its URL (a credential) in the journal. Reproduced with a sample value | Every message is redacted against the values read from the secret files; two tests, both failing on the old code |
| A4 | Every other task that reads a kubeconfig, token, key, bootstrap token, certificate key or generated password | | Already `no_log`. Five tasks read a secret but print none of it; each is listed in the test with its reason, and the test checks the reason still holds |
| A5 | Runbooks | Commands read tokens into variables and never print them; `docs/runbooks/vault-kubernetes-auth.md` passes the reviewer JWT to `vault write` on its command line (visible in `ps` during the call) | Recorded, not changed: a short window on a single-user host |
| A6 | Host files | `~/.kube/kubernetes-in-finance.conf` is `0600`. The secret files that containers read are `0644`, but inside `0700` directories | No change |

## The guard

`tests/test_no_secret_output.py` scans every task in `ansible/` (over 300)
and fails CI when:

- a task handles credential text (`client-key-data`, a token's `.data`, a
  generated password, the bootstrap token or certificate key) without `no_log`;
- a task uses a variable that a `no_log` task registered or set, without
  `no_log` itself (secrets cannot flow into a logged task);
- a task writes a key, token, password, URL credential or kubeconfig file
  without `no_log` or `diff: false`;
- a `debug` task shows a secret variable;
- a reviewed exception disappears or loses what made it safe.

Each rule was checked by mutation. Removing `diff: false` from A2, removing
`no_log` from the Prometheus token copy, restoring the 2026-11-22 monitoring
tasks, or unmasking A1 each fails the test.

## Test plan

| # | Test | Pass when |
|---|---|---|
| C1 | CI: the full test suite, including `test_no_secret_output.py` and the two new `test_dead_mans_switch.py` cases; ansible-lint | Green |
| C2 | The next run of playbook 13 | The sleep announcer still logs `-> ntfy: ok` and `-> healthchecks ping: ok` on resume |

## Backout

Revert. Nothing is applied.
