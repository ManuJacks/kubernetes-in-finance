# CHG-2026-12-05: earlyoom on the lab host, as code

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md) (action 2); [PRB-2026-11-22-hypervisor-spof](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md); [alert review 2026-12-05](../monitoring/alert-reviews/2026-12-05.md) Finding 3 |
| Configuration items | Lab host: package `earlyoom`, `/etc/default/earlyoom`; new role `host-memory-guard`, playbook `18-host-memory-guard.yml` |
| Implemented by | The platform owner, by hand, 2026-12-02 10:53 UTC (dpkg log). This change puts it into code; it does not change what runs |
| Risk | Low. The settings match what has run since 2026-12-02. Explicit `-m 10 -s 10` are earlyoom's defaults. A restart of earlyoom leaves the host unguarded for about a second |
| Error budget at approval | **Exhausted**, −97.2 min, 107.3 counted hours (2026-12-05 10:20Z). Allowed under freeze exception 1: a fix for the host memory exhaustion that spent most of the budget (INC-2026-12-01, 102.5 minutes) |
| Requested by | Platform owner, 2026-12-05 ("do all 4"); prepared by Claude |
| Status | **Part 1 done 2026-12-02 by hand, recorded retroactively here. Part 2 applied 2026-12-05 20:11 UTC** by the platform owner with the role |

## Justification

On 2026-12-01 the host ran out of memory and was reset, and the platform
was down 7 h 47 min. The kernel OOM killer had chosen a browser process
while the VMs held 10.7 GB. On 2026-12-02 the owner installed earlyoom. It
kills the browser and Teams first, never the VMs or their daemon. It acts at
10% free memory and swap, before the kernel's OOM killer would.

That is the only fix for the largest cost to the error budget, and it
existed only on the host. A rebuild of the host (DR phase 1) would lose it.

## What this does not fix

earlyoom decides **what dies**, not whether the workload fits. At 10:20 UTC
on 2026-12-05 the host had 3.2 GiB available and 10 GiB of swap in use.
Deciding what may run beside the VMs (INC-2026-12-01 action 2) is still the
owner's decision.

## Implementation

1. Role `host-memory-guard`: installs `earlyoom`, renders
   `/etc/default/earlyoom` from the role defaults (the owner's 2026-12-02
   values), enables the service.
2. Playbook `18-host-memory-guard.yml` (localhost, `become`).
3. Owner, on the host:

   ```bash
   ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook \
     ansible/playbooks/18-host-memory-guard.yml --ask-become-pass --check --diff
   ```

   Expected diff: the managed-file header and the explicit `-m 10 -s 10`.
   Then run it without `--check`.

## Verification

- `ansible-lint` (production profile), `yamllint` and the syntax check pass
  in CI.
- After the run: `systemctl is-active earlyoom` is `active`, and the
  journal line "Preferring to kill process names that match" shows the same
  regex as before.

## Implementation record, 2026-12-05

| Check | Result |
|---|---|
| First run reported done | Not applied: `/etc/default/earlyoom` still dated 2026-12-02, no managed header; only the `--check` run had happened. Found by checking the file, then rerun |
| Run without `--check`, 20:11:27 UTC | File rewritten: `# Ansible managed`, `-m 10 -s 10`, the same `--prefer` and `--avoid` regexes as 2026-12-02 |
| `systemctl is-active earlyoom` | `active`, restarted 20:11:28 UTC |
| Journal | "Preferring to kill process names that match regex `(^|/)(Isolated.Web.Co|firefox-bin|teams-for-linux)$`", "Will avoid killing ... `(qemu-system-x86|multipassd|Xorg|cinnamon|systemd|sshd)`", "sending SIGTERM when mem <= 10.00% and swap <= 10.00%" |

## Rollback

`sudo cp` the previous `/etc/default/earlyoom` back (the `--check --diff`
output shows it) and `sudo systemctl restart earlyoom`. To remove it,
`sudo apt-get remove earlyoom`.
