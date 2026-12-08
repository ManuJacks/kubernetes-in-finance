# ADR-001: Use Multipass for Local Infrastructure

- **Status:** **Accepted** 2026-12-08 by the platform owner, with the
  hypervisor limitation added below. In use since 2026-11-02; the formal
  acceptance was missing until the 2026-12-07 document review found it.
  Amendment prepared by Claude.
- **Date:** 2026-11-02

## Context

The project requires repeatable virtual infrastructure to demonstrate
Kubernetes architecture, failure scenarios and operational procedures.

The available development environment is a Linux Mint desktop with
16 GB RAM, an AMD Ryzen 5 3600X and Multipass 1.17 using QEMU.

## Decision

Use Multipass to provision Ubuntu virtual machines on the local host.

Use three Multipass zones to simulate infrastructure failure domains,
subject to validation of their networking behaviour.

## Alternatives considered

- **Cloud infrastructure:** More realistic independent failure domains,
  but introduces cost and external dependencies.
- **Nested virtualization using another hypervisor:** More configuration
  and operational overhead without a clear initial benefit.
- **Containers instead of VMs:** Insufficient isolation for demonstrating
  node-level and operating-system failure scenarios.

## Consequences

Positive:
- Local and repeatable infrastructure.
- No cloud consumption charges.
- Ability to simulate node failures and rebuild environments.
- Suitable for public, reproducible lab instructions.

Limitations:
- All VMs share one physical host.
- Multipass zones are not independent physical availability zones.
- Host resource constraints affect all virtual machines.
- Local networking may differ from cloud networking.
- The Multipass daemon (`multipassd`) is itself a single point of failure,
  in software as well as hardware. On 2026-11-22 it crashed while stopping
  one VM, and its failed restarts removed the zone networks of every VM:
  the API was down for 12.5 minutes
  ([INC-2026-11-22](../incidents/INC-2026-11-22-api-outage-multipassd.md),
  [PRB-2026-11-22-hypervisor-single-point-of-failure](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)).
  Bounded by the [multipassd crash runbook](../runbooks/multipassd-crash.md),
  the `MultipassdDown` alert, and the rule that hypervisor changes are rated
  High, platform-wide ([GOVERNANCE_MODEL.md section 3.2](../../GOVERNANCE_MODEL.md#32-assess)).
  It remains a known error until upstream fixes the defect or the nodes span
  more than one host.

## Validation

- Verify zone assignment for each VM.
- Verify inter-zone connectivity.
- Test VM stop/start and failure scenarios.
- Measure host memory and CPU consumption.
- Document the limitations of simulated availability zones.
