# CHG-2026-12-07: node hygiene, patching and the platform-wide risk rule

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)), before
the change is applied.

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [PRB-2026-11-22-node-memory-exhaustion](../problems/PRB-2026-11-22-node-memory-exhaustion.md) actions 4, 7 and 8; [PRB-2026-11-22-hypervisor-single-point-of-failure](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md) action 6. All overdue (due 2026-11-22 to 2026-12-06), found in the 2026-12-07 document review |
| Configuration items | New role `node-hygiene` (moved out of `common`); playbooks `01-common.yml` and `02-load-balancers.yml`; new playbook `21-patch-nodes.yml`; [node patching runbook](../runbooks/node-patching.md); [GOVERNANCE_MODEL.md](../../GOVERNANCE_MODEL.md) section 3.2; `scripts/ci/check_change_record.py` |
| Implemented by | The platform owner: playbook 01 on the workers now; playbook 02 when the freeze ends; the first patch run (workers) |
| Risk | **Low** for what is applied now: two files removed from each worker, and a role refactor that changes nothing on the cluster nodes. The patch run is rated in its runbook (Medium for control planes and load balancers) |
| Error budget at approval | **Exhausted**, −91.5 min (2026-12-07 20:25Z), 117.2 counted hours. Applied now under freeze exception 3 (the workers, off the API path; undone by re-running the previous `01-common.yml`). The load balancers (action 8) are on the API path and wait until the budget is at least Low. The first patch run on the workers is allowed by exception 2 (security fixes) |
| Requested by | Platform owner, 2026-12-07 ("go A and B"); prepared by Claude |
| Status | **Built and tested in CI. Not applied.** Owner steps below |

## Justification

| Action | The gap |
|---|---|
| Node memory, 4: a patching policy | Since 2026-11-22 no VM updates itself (a background apt run took worker2 down). Action 1 accepted that trade-off "only together with action 4". Nothing has been patched since |
| Node memory, 7: no etcd tools on workers | `01-common.yml` installed `etcdctl` and `etcdutl` on every node. Workers hold no etcd data; the tool is unused there and one more way to reach etcd from a node that runs tenant pods |
| Node memory, 8: hygiene on the load balancers | The hygiene tasks lived in `roles/common`, which `02-load-balancers.yml` does not run. The load balancers still run apt timers, the same background apt that took worker2 down, on the API path |
| Hypervisor, 6: hypervisor changes are platform-wide | Only the worker resize runbook rated its change High. There was no general rule, and nothing checked it |

## Design

**Action 8 (load balancers).** The hygiene tasks move unchanged from
`roles/common` to a new role, `node-hygiene`, which both 01 (first) and 02
(first) run. On the cluster nodes nothing changes: the same tasks, applied
from a different role.

**Action 7 (etcd tools).** `01-common.yml` splits: `etcd-tools` runs on
`control_plane` only, and a third play removes `/usr/local/bin/etcdctl`,
`etcdutl` and the download cache from the workers. Nothing runs them on a
worker: `11-time-sync.yml` and `17-restore-control-plane.yml` use them on
control planes only.

**Action 4 (patching).** The policy and procedure are in the
[node patching runbook](../runbooks/node-patching.md): monthly, and within 7
days of a high or critical security notice; one VM at a time; workers, then
control planes, then load balancers, each as its own run; Kubernetes packages
stay held; every run logged. Playbook 21 does it:

- It refuses without an explicit `patch_group`, or unless every node is
  Ready and none is cordoned.
- Per VM: an etcd snapshot first on a control plane; drain; `apt upgrade`
  (safe); reboot only if required; wait for Ready; uncordon.
- **Drain before apt:** on 1.5 GiB workers, apt is the memory spike that
  caused INC-2026-11-22.
- It stops at the first failure and leaves that node cordoned.

**Hypervisor action 6 (rule).** [GOVERNANCE_MODEL.md section 3.2](../../GOVERNANCE_MODEL.md#32-assess):
a change to the hypervisor or host networking is **High, platform-wide**.
Its record states the rating, the fresh etcd snapshot, and that the owner is
watching. The `change-record` CI check enforces the first two: a pull request
touching `terraform/`, the multipass and host-network scripts,
`roles/host-networking` or playbook 09 fails unless its change record says
`| Risk | **High` and names the etcd snapshot. This brings those five scripts
under the check for the first time; the rest of `scripts/` stays outside it
(an open owner decision).

## Implementation (owner)

**Now (workers, off the API path):**

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/01-common.yml --limit workers --tags etcd-tools --check --diff
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/01-common.yml --limit workers --tags etcd-tools
```

`--tags etcd-tools` runs only the removal play; the rest of 01 is not
re-run. The check run should report two changed tasks per worker (the two
binaries, then the download cache). Anything else: stop, and paste it.

**First patch run (workers):** as in the
[runbook](../runbooks/node-patching.md#run), with `-e patch_group=workers`.
Log it in the runbook's patch log.

**When the budget is at least Low (load balancers):**

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/02-load-balancers.yml --tags node-hygiene --check --diff
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/02-load-balancers.yml --tags node-hygiene
```

`--tags node-hygiene` runs only the hygiene tasks: HAProxy and keepalived
are not touched.

## Test plan

| # | Test | Pass when |
|---|---|---|
| N1 | CI: `tests/test_node_hygiene.py` (both playbooks run node-hygiene first; etcd-tools only on control planes and removed from workers; patch run one VM at a time, `max_fail_percentage: 0`, `upgrade: safe`, snapshot, drain, upgrade, reboot, Ready, uncordon in that order; explicit group; refuses an unhealthy cluster). `tests/test_change_record_check.py` (platform-wide paths need High and the snapshot; read from the head of the range in a real repository). `ansible-playbook --syntax-check` on 01, 02 and 21 | CI green |
| N2 | After the workers' run: `ansible workers -m command -a 'ls /usr/local/bin'` | No `etcdctl` or `etcdutl` on either worker; `kubectl get nodes` all Ready |
| N3 | First patch run on the workers | Both workers patched one after the other, Ready and uncordoned; a row in the patch log. Then PRB node-memory action 4 is Done |
| N4 | After the freeze: playbook 02 with `--tags node-hygiene` | `systemctl is-enabled apt-daily.timer` is `disabled` on both load balancers. Then action 8 is Done |
| N5 | The next pull request that touches `terraform/` or a multipass script | The `change-record` check fails without the High rating and passes with it |

## Backout

Revert this change. On the workers, rerun the previous `01-common.yml` to
reinstall the etcd tools. Nothing else is applied to undo.
