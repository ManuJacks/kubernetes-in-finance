# INC-2026-12-01: Lab host ran out of memory and was reset; platform down for 7 h 47 min

Written with the production-debug Incident template, on 2026-12-05, from the
host's systemd journal and Prometheus. It was not recorded at the time; the
error budget review of 2026-12-05 found it. Related problem:
[PRB-2026-11-22-hypervisor-spof](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)
(one host runs everything) and
[PRB-2026-11-22-node-memory-exhaustion](../problems/PRB-2026-11-22-node-memory-exhaustion.md).

| Field | Value |
|---|---|
| State | Resolved |
| Short description | Lab host out of memory, reset; platform VMs then stopped until the next session |
| Configuration item | Lab host (16 GB RAM, 8 GB swap): every platform VM, host Prometheus and Alertmanager, Vault |
| Assignment group | Platform Engineering |
| Impact | **1 - High**: the platform API, and Vault, were unavailable |
| Urgency | **2 - Medium**: no one was using the platform at the time; the outage continued while the host was idle |
| Priority | **2 - High (Sev 2)** by the severity matrix. Lab platform: no customers or business services exist |
| Detected by | `NodeMemoryPressureWarning` (ticket) 15:31 UTC and `NodeMemoryPressureCritical` (page) 16:10 UTC, on the host (`instance=127.0.0.1:9100`); delivered to ntfy (7 notifications 16:30–18:30 UTC, 0 failed) |
| Caused by | Memory exhaustion on the host: the platform VMs and desktop applications together exceeded RAM and swap |
| Resolution code | Workaround: host reset; VMs started again 2026-12-02 00:29 UTC |

## Description (business impact)

The Kubernetes API through the VIP failed from 16:54 UTC on 2026-12-01 to
00:41 UTC on 2026-12-02: 7 h 47 min. Vault was sealed from 16:51 UTC by the
host reset, and **is still sealed on 2026-12-05**: it has no auto-unseal
([CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md), deferred).

Error budget consumed: about 103 minutes, the largest single cost in the
30-day window. Only the time to 18:29 UTC counted: the host was suspended
from then until 00:27 UTC, and suspended time is not counted
([error budget policy](../observability/error-budget-policy.md)). With the
2026-11-29 DR rehearsal (48.5 minutes, not declared as maintenance), it
leaves the budget at about −98 minutes on 2026-12-05.

## Work notes (UTC)

| Time | Observation or action | Classification | Source |
|---|---|---|---|
| 15:31 | `NodeMemoryPressureWarning` firing on the host | fact | `ALERTS` |
| 15:56:51 | journald: "Under memory pressure"; repeated 42 times until the reset | fact | systemd journal |
| 16:03:48 | Kernel OOM killer: swap free 0 of 8 GB. Largest users: the VMs' `qemu-system-x86` 6.0 GB resident + 4.7 GB swapped; `copilot-language-server` (an editor extension) 4.8 GB + 0.8 GB; a browser content process 1.8 GB, which was killed | fact | kernel log |
| 16:10 | `NodeMemoryPressureCritical` (page) firing | fact | `ALERTS` |
| 16:48:09 | Last journal line of the boot | fact | systemd journal |
| 16:48:47 | Host boots. Firmware gives the previous reset as "ACPI power state transition": a power-button reset or power loss, not a kernel panic. Journal and root filesystem recovered after an unclean stop | fact | kernel log |
| 16:48:53 | multipassd starts all seven VMs automatically | fact | multipassd |
| 16:50:47–16:57:39 | All seven VMs receive a shutdown request (ACPI `POWERDOWN`, as `multipass stop` sends) and stop cleanly | fact | multipassd QMP events |
| 16:51 | `VaultSealed` (page) and `EtcdBackupFailed` firing | fact | `ALERTS` |
| 16:54 | API probe through the VIP fails from here | fact | `probe_success` |
| 16:57 | `ApiAvailabilityFastBurn` (page) firing | fact | `ALERTS` |
| 18:29 | Host suspended | fact | kernel log |
| 00:27 (Dec 2) | Host resumes; VMs started 00:29–00:31 | fact | kernel log, multipassd |
| 00:41 (Dec 2) | API probe succeeds again | fact | `probe_success` |

Who stopped the VMs, and why, is not in the host's records. The pattern (a
reset under memory pressure, then every VM stopped within 7 minutes of the
automatic start) is consistent with an owner freeing memory, but that is
an inference.

## Contributing factors

1. **The host is over-committed.** The VMs alone held 10.7 GB (resident and
   swapped) of a 16 GB host. Desktop work on the same host, here an editor's
   language server at 5.6 GB, exhausts it. PRB-2026-11-22-hypervisor-spof
   already records one host as a single point of failure.
2. **The page did not lead to action before the reset.** The critical
   memory page fired 38 minutes before the reset and was delivered.
3. **Nothing recorded the incident.** It was found four days later, from the
   error budget. The burn-rate pages fired, but no record was opened.
4. **Vault stays sealed after any host restart** until three unseal shares
   are entered, and nothing reminds anyone beyond the standing alert.

## Actions

| # | Action | Owner | State |
|---|---|---|---|
| 1 | Unseal Vault (three shares) | Platform owner | **Done 2026-12-05**, four days after the reset. The overdue restore drill then passed, 6/6 in 115 s ([results](../runbooks/vault-restore-drill.md#results)) |
| 2 | Decide the host's memory budget: what may run beside the VMs, or smaller VMs | Platform owner | **Done 2026-12-05.** The owner installed earlyoom on 2026-12-02. It kills the browser and Teams first and never the VMs. Put into code by [CHG-2026-12-05-host-memory-guard](../changes/CHG-2026-12-05-host-memory-guard.md). **Budget decided 2026-12-05:** the [capacity model](../architecture/capacity-model.md) caps the platform VMs at 10.5 GiB, keeps a 6 GiB reserve of memory and swap (`HostMemoryHeadroomLow`), and pages when exhaustion is due within the hour (`HostMemoryExhaustionPredicted`, which would have paged 27 minutes before this OOM kill). The owner confirmed that the desktop applications are needed beside the platform, so the reserve is kept for them and the VMs do not grow |
| 3 | Every incident record cites its budget burn, and an unexplained burn of more than 30 minutes gets a record: added to the [error budget policy](../observability/error-budget-policy.md) on 2026-12-05, and alerted on by `ApiAvailabilityBurnNeedsRecord` (CHG-2026-12-05-host-capacity) | Platform Engineering | Done |

## Evidence

- Host journal, boots `aa543036…` (ended 2026-12-01 16:48:09 UTC) and
  `7dabbf41…`: memory-pressure lines, the OOM report, the reset reason,
  multipassd VM events.
- Prometheus: `probe_success{job="api-vip"}`, `ALERTS`,
  `alertmanager_notifications_total`,
  `slo:api_availability:error_budget_remaining_minutes`.
