# Capacity model: the lab host

Status: **adopted 2026-12-05** at the platform owner's request
([CHG-2026-12-05-host-capacity](../changes/CHG-2026-12-05-host-capacity.md)).
It closes action 2 of
[INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md)
("decide the host's memory budget"). The owner can change any number here;
`tests/test_capacity_model.py` keeps the numbers, Terraform and the alert
rules in step.

**Owner decision, 2026-12-05:** the desktop applications (browser, Teams,
editor) are needed and keep running beside the platform. The 6 GiB reserve
exists for them. So the platform adapts, not the desktop: the VM ceiling
stays at 10.5 GiB, and new platform or tenant memory must fit inside it.

## Why memory is the constraint

One desktop host runs everything
([PRB-2026-11-22-hypervisor-spof](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)):
the seven platform VMs, the host services, and the owner's desktop. CPU
has room: 12 threads, and the VMs ask for 10 vCPUs that are mostly idle.
Memory does not. Twice in two weeks the host ran out:

| Date | What happened | Cost |
|---|---|---|
| 2026-11-22 | worker2 exhausted inside its VM ([INC-2026-11-22](../incidents/INC-2026-11-22-worker2-memory-exhaustion.md)) | 18 minutes on one worker; workers later resized to 1.5 GiB |
| 2026-12-01 | VMs (6.0 GB resident, 4.7 GB in swap) plus an editor's language server (4.8 GB) exhausted RAM and the 8 GiB swap; OOM kill at 16:03Z, host reset 16:48Z | About 103 budget minutes |

## The budget

Host: **15.5 GiB RAM**, **23.8 GiB swap** (enlarged from 8 GiB on 2026-12-02).

| Consumer | Allocation | Source |
|---|---|---|
| Control planes, 3 × 2 GiB | 6.0 GiB | `terraform/main.tf` `local.nodes` |
| Workers, 2 × 1.5 GiB | 3.0 GiB | `terraform/main.tf` `local.nodes` |
| API load balancers, 2 × 698 MiB | 1.4 GiB | `terraform/main.tf` `local.load_balancers` |
| **Platform VMs** | **10.4 GiB**, ceiling **10.5 GiB** | Enforced by `tests/test_capacity_model.py` |
| Host services: monitoring stack, Vault, multipassd, Jenkins and registry (lab) | about 0.9 GiB, measured 2026-12-05 | `docker stats`, `ps` |
| Desktop | about 4.2 GiB of RAM; beyond that, swap | What remains |
| **Reserve** | **6 GiB of memory and swap** (`MemAvailable + SwapFree`) | `HostMemoryHeadroomLow` |

The platform is sized to fit in RAM with the desktop light. A heavy
desktop (a browser plus an editor's language server) does not fit in RAM
and lives in swap. That is accepted, because the large swap absorbs it and
the alerts below say when it stops absorbing.

## Rules

1. **The platform VMs stay at or under 10.5 GiB.** Growing a VM, or adding
   one, needs a change record that updates this table and the ceiling.
   With the desktop, more than that cannot fit in 15.5 GiB.
2. **Headroom under 6 GiB raises a ticket** (`HostMemoryHeadroomLow`, 10 min).
   Close the heavy desktop applications first. earlyoom acts at about
   4 GiB (10% of RAM and 10% of swap free;
   [host memory guard](../changes/CHG-2026-12-05-host-memory-guard.md)),
   so the ticket comes before anything is killed. RAM alone tickets at 92% on
   the host (`NodeMemoryPressureWarning`; 85% on cluster nodes), because the
   desktop is expected to use it
   ([CHG-2026-12-30](../changes/CHG-2026-12-30-host-memory-ticket.md)).
3. **A trend to exhaustion within the hour pages**
   (`HostMemoryExhaustionPredicted`: headroom under 3 GiB and falling to
   zero within an hour, 5 min). Backtested on 2026-12-01 it would have paged
   at 15:37Z, 27 minutes before the OOM kill. `NodeMemoryPressureCritical`
   paged at 16:10Z, after it.
4. **earlyoom kills the desktop first, never the VMs**
   (`host_memory_guard_prefer` and `_avoid`).
5. **Workloads inside the cluster are bounded by the workers' 3 GiB.**
   Tenant quotas (ADR-010) and `TenantQuotaNearlyFull` keep them in it. The
   reference workload (pull request #42) waits for this budget, which now
   exists, and for the error budget to be at least Low.

## Backtest, 2026-11-22 to 2026-12-05

| Alert | Would have fired | Notes |
|---|---|---|
| `HostMemoryExhaustionPredicted` | 3 times: 11-27 17:23Z, 12-01 15:37Z, 12-02 00:47Z | All under the old 8 GiB swap, all real exhaustion trends (12-02: VMs starting after the reset). None since swap was enlarged |
| `HostMemoryHeadroomLow` | 17 times, none since 2026-12-02 | The host lived below the reserve most days with 8 GiB of swap. That was the undersizing that led to INC-2026-12-01 |
| Sustained swap-in above 1000 pages/s for 15 min | Never, including 2026-12-01 | So no thrashing alert: the failure here is exhaustion, not thrashing |

## Disk

Each worker has 20 GiB. On 2026-12-05 worker2 reached 82% from old
production-debug images, and `NodeDiskSpaceFillingFast` (since 2026-12-23
`NodeDiskSpaceLow`) raised a ticket
(cleared by removing unused images). The kubelet's image garbage collection
starts at 85%, so the ticket at 80% comes first.

## The capacity lever

More RAM is the only change that removes the trade-off between the
platform and the desktop. A 32 GB host would fit both, with the reserve,
and allow a third worker. Until then, this budget is the limit.
