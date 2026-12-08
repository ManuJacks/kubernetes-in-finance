# Runbook: monthly patch run

**Policy** (PRB-2026-11-22-node-memory-exhaustion action 4). The platform
VMs do not update themselves: apt timers, unattended upgrades and the login
scripts that run apt are off (`roles/node-hygiene`), because a background
apt run took a 950 MiB worker NotReady on 2026-11-22. That trade-off is
accepted only together with this run:

- **Monthly**, in the first week, and within 7 days of a security notice
  rated high or critical for a package on the VMs (Ubuntu Security Notices).
- **One VM at a time**, workers first, then control planes, then load
  balancers. Each group is a separate run, so a problem stops the month's
  patching before it reaches the next group.
- **Packages only.** Kubernetes packages stay held at their pinned version.
  containerd, runc, the CNI plugins and etcd tools are release binaries
  installed by their roles. Upgrading any of them is its own change.
- **Every run is logged** below.

## Error budget

| Group | Budget Healthy or Low | Budget Exhausted (freeze) |
|---|---|---|
| Workers | Normal change control | Allowed: exception 2 (security fixes), off the API path. Tenant pods are drained and rescheduled |
| Control planes | Normal change control, one at a time, owner watching | Only for a high or critical security notice, under exception 2, with the owner watching. Otherwise wait |
| Load balancers | As control planes. Each reboot moves the VIP (about 4 s) | As control planes |

Control planes and load balancers are on the API path. A patch run there is
a change on the [platform-wide risk list](../../GOVERNANCE_MODEL.md#32-assess)
only if it touches the hypervisor or host networking, which this run does
not; it is rated **Medium**.

## Run

```bash
cd ~/Code/kubernetes-in-finance && git pull --ff-only
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook ansible/playbooks/21-patch-nodes.yml -e patch_group=workers
# next month's order continues with:
#   -e patch_group=control_plane
#   -e patch_group=load_balancers
```

The playbook:

1. Refuses unless every node is Ready and none is cordoned.
2. For each VM in turn: on a control plane, takes a fresh etcd snapshot
   (`etcd-backup.service`); drains the node; applies `apt upgrade` (safe);
   reboots if `/var/run/reboot-required` exists; waits until the node is
   Ready; uncordons it.
3. Load balancers: the same without drain; checks that HAProxy and
   keepalived are active after a reboot.
4. Stops at the first failure (`max_fail_percentage: 0`), leaving the failed
   node cordoned for a human.

**Drain first, then apt.** On 1.5 GiB workers, apt is itself the memory
spike that caused INC-2026-11-22; with the pods gone there is room for it.

## If it stops

- Drain timed out: a pod without a controller, or a PodDisruptionBudget.
  `kubectl get pods -A -o wide --field-selector spec.nodeName=<node>`;
  resolve, then rerun. The playbook re-drains the same node.
- The node did not come back Ready within 5 minutes: as for
  `KubeNodeNotReady` ([kubernetes-workloads](kubernetes-workloads.md)). The node stays
  cordoned until a human uncordons it.
- apt failed: read the error in the output. Nothing was rebooted.

## Patch log

| Date | Group | Packages | Reboots | Notes |
|---|---|---|---|---|
| | | | | First run pending (policy written 2026-12-07) |
