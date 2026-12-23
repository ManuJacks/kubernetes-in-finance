# Error budget policy: Kubernetes API

- **Owner:** platform owner
- **Applies to:** every change to the platform, and every planned exercise
- **Rules:** `monitoring/prometheus/rules/api-availability-slo.yml`,
  `monitoring/prometheus/rules/planned-maintenance.yml`
- **Adopted:** 2026-11-30, with [CHG-2026-11-30-realistic-error-budget](../changes/CHG-2026-11-30-realistic-error-budget.md)

The budget is a decision tool, not a score. When it is spent, the policy
says which work stops and which may go ahead.

## The objective

**99%** of the time the host is awake, the Kubernetes API (`/readyz`
through the VIP) answers, over a rolling 30 days.

| Rule | Why |
|---|---|
| **Only awake time counts.** The SLI is the 10-second probe; while the host sleeps there are no probes, so sleep neither spends nor earns budget | The host is a laptop-class workstation that suspends most nights. Nobody can use the platform while it sleeps, so it is not an outage |
| **The first 5 minutes after a gap don't count** (fewer than 25 of the last 30 probes) | All 8 wakes from 21 to 30 November failed exactly one probe while the VMs resumed. That is the cost of suspending, not a fault to page on. A real outage that starts at resume still counts after 5 minutes |
| **Declared maintenance doesn't count** (see below) | A planned, announced window is not a surprise to anyone |
| **The target is 99%, not 99.9%** | Measured: the host is awake about 280 hours per 30 days (9.4 h a day). 99.9% of that is 17 minutes, less than one multipassd crash (12.7 minutes on 2026-11-22). 99% is about **168 minutes**: room for one DR rehearsal or a couple of host incidents, but not for both in one month without consequences |

Unplanned availability from 21 to 30 November, excluding the DR, was
99.58% (19.4 minutes of failures in 77.7 counted hours). 99% is below what
the platform achieves on a normal week. The budget is spent only by real
incidents, or by planned work that wasn't declared.

### Alerts on the budget

Burn rates are calculated on the 280 awake hours, not on 720 calendar hours.
On calendar hours, a 1-hour window would look like 1/720 of the month
instead of 1/280.

| Alert | Fires when | Severity |
|---|---|---|
| `ApiAvailabilityFastBurn` | 2% of the budget in 1 hour: error ratio > **0.056** over 1 h and 5 m. A full outage pages after about 4.5 minutes | page |
| `ApiAvailabilitySlowBurn` | 5% of the budget in 6 hours: error ratio > **0.0233** over 6 h and 30 m | page |
| `ApiAvailabilityBudgetErosion` | Faster than the SLO allows over 3 days | ticket |
| `ApiAvailabilityBudgetExhausted` | Budget below zero for 1 hour, with at least 24 counted hours in the window | ticket: this policy's freeze applies |

`slo:api_availability:error_budget_remaining_minutes` shows the budget
in minutes, which is how this policy talks about it.

## Budget states and what they decide

| State | Remaining budget | Changes | Planned disruptive exercises (DR, game day, fault injection on the API path) |
|---|---|---|---|
| **Healthy** | ≥ 50% | Normal change control | Allowed, inside a declared window |
| **Low** | 0–50% | Normal change control, one change in flight at a time. Admission controls start in warn or audit mode | Only if the exercise's expected cost fits in what is left |
| **Exhausted** | < 0 | **Freeze**, with the exceptions below | **None** |
| **Not enough data** | Fewer than 24 counted hours | Treated as Low | Treated as Low |

### During a freeze (Exhausted)

Allowed:

1. Fixes for whatever spent the budget.
2. Security fixes.
3. Changes that are off the API path and can be undone in one step. The
   API path is the host and multipass, the load balancers (HAProxy and
   keepalived), the control-plane VMs, etcd, and kubeadm or kubelet
   versions. The change record must say why the change is off the path.

Not allowed:

- Any change on the API path: Kubernetes upgrades, load-balancer changes,
  multipass upgrades, control-plane resizing.
- Changes whose blast radius is cluster-wide but invisible to this SLO,
  such as kube-system network policy. This SLO measures only the API, so
  it would not show the damage.
- Planned disruptive exercises.
- In both freeze and Low, new admission controls start in warn or audit
  mode. They are switched to enforce only after their drill shows no
  unexpected warnings.

The freeze ends when the remaining budget is back above zero. A freeze can
be overridden only by the platform owner, recorded in the change record as
"Error budget exception", with the reason.

### Every change record states the budget

Each change record gets a row: `Error budget at approval | <state>, <remaining
minutes>, <counted hours>`. A change that the freeze would block cites
its exception number (1–3 above) or the owner's override.

### Every incident record states the budget it consumed

An incident record dated from 2026-11-30 says `Error budget consumed`, in
minutes. When the budget falls by more than 30 minutes and no incident or
change record explains it, open an incident record for it. This was added
after
[INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md),
which spent 103 minutes and was found only four days later.
`ApiAvailabilityBurnNeedsRecord` (ticket) raises it: more than 30 failed
minutes of counted time in 24 hours. If a record already explains the
burn, link it in the ticket and silence the alert.

`tests/test_error_budget.py` enforces both rules for records dated from
2026-11-30. A change record made during a freeze must cite exception 1, 2
or 3, or the owner's **Error budget exception**.

## Planned maintenance

A window is declared in `monitoring/prometheus/rules/planned-maintenance.yml`,
in the form that file describes. Rules:

- **Merged to `main` before it starts**, with its change record. A window
  is never added after the event. That would make the budget meaningless.
- At most **4 hours** per window and **8 hours** per 30 days.
  `tests/test_error_budget.py` enforces both limits and the record link.
- Anything that runs past the window, or causes failures outside it, is
  counted.

## Not covered

- **Tenant workloads have no SLO.** The probe measures the API only, so a
  tenant outage, a CoreDNS failure or a broken network policy spends no
  budget. This is why the freeze also blocks cluster-wide changes the SLO
  can't see.
- **The probe runs from the same host as the cluster.** It can't see a
  failure that takes the host down with it (the
  [physical host boundary](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)).
- **The 280-hour constant** is a measurement from the first 9 days.
  The fortnightly [alert review](../monitoring/alert-review.md) compares it
  with `sli:api_availability:counted_hours_30d` and adjusts the burn-rate
  thresholds if they differ by more than 25%.

## Decisions made under this policy

### 2026-11-30: first state, freeze

| | |
|---|---|
| State | **Exhausted**: remaining −46% (**−21.5 minutes**), error ratio 1.46% over 77.7 counted hours (Prometheus at 04:41Z). History from 21 November was backfilled with the same SLI rule (`promtool tsdb create-blocks-from rules`), so the window starts at the first probe |
| What spent it | DR rehearsal 2026-11-29 19:51–20:41Z: **48.5 minutes**. INC multipassd 2026-11-22: 12.7. 2026-11-23 19:18Z: 6.7. Wakes: none (grace). The DR was planned, but it was not declared as a window, so it counts. It is not excluded retroactively |
| Without the DR | About 58% remaining: Healthy |
| Projected end of freeze | After about 36 more clean counted hours, around **2026-12-04**, if nothing else fails |

Decisions:

1. **Branch protection on `main`**
   ([CHG-2026-11-30-branch-protection](../changes/CHG-2026-11-30-branch-protection.md)):
   allowed, exception 3. It changes GitHub only, and nothing on the cluster
   or the host.
2. **Flux, source and kustomize controllers**
   ([CHG-2026-11-30-flux-gitops](../changes/CHG-2026-11-30-flux-gitops.md)):
   allowed, exception 3. The controllers run on the workers and apply the
   tenant, admission and network-policy objects already in `main`. None of
   these are on the API path. Undone with `kubectl delete -k kubernetes/flux`;
   the objects it manages stay in place.
3. **Image signature verification**
   ([CHG-2026-11-30-image-verification](../changes/CHG-2026-11-30-image-verification.md)):
   allowed, exceptions 2 and 3. It applies only in tenant namespaces that
   opt in, and is off the API path. Because of the freeze it starts in
   **warn** mode and is switched to enforce only after the drill passes.
   *Outcome:* warn from 05:00Z; switched to enforce at 12:46Z after 7.5
   hours with no warning for any tenant pod (budget still Exhausted;
   exception 2).
4. **Deferred until the budget is at least Low:** kube-system default deny
   (phase 2; cluster-wide and invisible to this SLO), and any planned DR or
   game day. The next exercise that takes the API down must be declared as
   a window first.
5. **Lesson:** the DR alone spent the month's budget, because it wasn't
   declared. From now on, a planned exercise that takes the API down is
   declared as a window in advance.

### 2026-12-05: still frozen; the freeze's records reviewed

| | |
|---|---|
| State | **Exhausted**: remaining −152% (**−97.5 minutes**), error ratio 2.52% over 107.1 counted hours (Prometheus at 09:48Z) |
| What spent it | [INC-2026-12-01](../incidents/INC-2026-12-01-host-memory-exhaustion.md), host memory exhaustion and reset: **about 103 minutes**, recorded only on 2026-12-05. DR rehearsal 2026-11-29: 48.5. 2026-12-02 00:00Z and 19:00Z hours: 9.3 and 7.2 (the host reboot on 2026-12-02 19:04–19:11Z) |
| Projected end of freeze | Not before the DR leaves the 30-day window (2026-12-29) and INC-2026-12-01 does (2026-12-31), if nothing else fails |

Decisions:

1. **Four December change records did not state the budget.** They now
   do, retroactively:
   [containerd certs.d](../changes/CHG-2026-12-04-containerd-registry-certs-d.md),
   [production-debug SLO](../changes/CHG-2026-12-05-production-debug-slo.md)
   and [CI detection](../changes/CHG-2026-12-05-ci-detection.md) under
   exception 3, and [audit exec](../changes/CHG-2026-12-04-audit-exec.md)
   as an owner override, since it restarted the API servers. That
   classification was reviewed and confirmed on 2026-12-05 at the
   owner's delegation (see the record).
   `tests/test_error_budget.py` now fails a record that omits the row, or
   one made during a freeze without an allowance.
2. **Unrecorded burns get a record.** See
   [Every incident record states the budget it consumed](#every-incident-record-states-the-budget-it-consumed).
3. **Flux installs production-debug** from its signed Helm chart
   ([CHG-2026-12-05-flux-production-debug](../changes/CHG-2026-12-05-flux-production-debug.md)):
   allowed by the platform owner's **Error budget exception**. The chart
   includes cluster-wide admission policies, so no freeze exception covers
   it; the reason is recorded in the change.
4. **The freeze holds; no further overrides are proposed.** This freeze
   has had two owner overrides in two days (audit exec on 2026-12-04, Flux
   on 2026-12-05). A third would mean the freeze is not deciding anything.
   The follow-through work of 2026-12-05 uses only exceptions 1 and 3 and
   touches nothing on the API path:
   [host memory guard](../changes/CHG-2026-12-05-host-memory-guard.md)
   (exception 1, the cause of INC-2026-12-01),
   [RPO unknown](../changes/CHG-2026-12-05-rpo-unknown.md) and the
   external dead man's switch (CHG-2026-12-05-dead-mans-switch, its own
   pull request) (exception 3, host monitoring). The reference workload
   (CHG-2026-12-05-reference-ledger, its own pull request) is built and
   tested in CI only. It is not deployed until the budget is at
   least Low and the host memory budget is decided.
   *Not decided here:* revising the objective instead of waiting. That is
   the owner's call. The data does not force it. Counted hours run at about
   215 per 30 days against the 280 the thresholds assume, which is inside
   the 25% band ([alert review 2026-12-05](../monitoring/alert-reviews/2026-12-05.md),
   Finding 5).

### 2026-12-07: still frozen; two changes under exception 3

| | |
|---|---|
| State | **Exhausted**: **−96.5 minutes** remaining (Prometheus at 02:25Z), recovering slowly as clean hours accrue |
| Projected end of freeze | Unchanged: not before 2026-12-29 |

Decisions:

1. **Automatic Vault backups**
   ([CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md)):
   allowed, exception 3. Vault runs on the host, off the API path, and the
   timer is disabled in one step.
2. **Dead man's switch on healthchecks.io**
   ([CHG-2026-12-07](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)):
   allowed, exception 3. Host monitoring only; pausing the check undoes it.
3. No owner override since 2026-12-05. The host memory budget was decided
   on 2026-12-05 ([capacity model](../architecture/capacity-model.md)), so
   the reference workload now waits only on the budget being at least Low,
   its storage ([ADR-013](../decisions/ADR-013-tenant-persistent-storage.md))
   and a signed release.

### 2026-12-14: still frozen; Prometheus's reading is not the state

| | |
|---|---|
| State | **Exhausted**, by the records. Prometheus reads **+46.5 minutes (100%)** over 77.5 counted hours, because its size cap deleted everything before 2026-12-07 16:11Z, including the failures that exhaust the budget ([PRB-2026-12-14](../problems/PRB-2026-12-14-prometheus-size-retention.md)) |
| Projected end of freeze | Unchanged: not before **2026-12-31**. Even at 280 counted hours the allowance is 168 minutes, and the DR rehearsal (48.5), INC-2026-12-01 (about 103) and the 2026-12-02 reboot (16.5) stay in the window until 2026-12-29, 2026-12-31 and 2027-01-01 |

Decisions:

1. **Until 2027-01-07, the state comes from the records.** That is 30 days
   after the oldest retained data; from then on Prometheus's window is
   whole again. Until then a change record states both: Prometheus's
   figure, and the state by the records with its reasoning.
2. **The size cap is fixed and watched**
   ([CHG-2026-12-14-prometheus-retention](../changes/CHG-2026-12-14-prometheus-retention.md)):
   allowed, exception 1 (it fixes what corrupted the budget's measurement)
   and exception 3 (host monitoring).
3. **After 2026-12-31,** with INC-2026-12-01 out of the window, the only
   recorded failures left are the 2026-12-02 reboot's 16.5 minutes (until
   2027-01-01). Prometheus's own figure then agrees with the records in
   direction, so the post-freeze changes
   ([local-path storage](../changes/CHG-2026-12-08-local-path-storage.md)
   first) may start once it reads Low or Healthy on 2026-12-31 or later.

### 2026-12-23: the first KPI 5 drill, during the freeze

| | |
|---|---|
| State | **Exhausted**, by the records (2026-12-14 decision 1). Prometheus reads about +83 minutes, which is not valid |
| Decision | The platform owner ran the workload recovery drill now ("run the KPI 5 drill now"), after the [alert review of 2026-12-23](../monitoring/alert-reviews/2026-12-23.md) (Finding 4) left the choice to them |
| Why it is not deferred | The 2026-11-30 decision 4 deferred "any planned DR or game day". This drill powers off **one worker**; the API stays up. Its ticket had fired every awake hour since 2026-12-16 for evidence that has never existed |
| Budget spent | **None.** 61 of 61 API probes succeeded from 19:18 to 19:28Z |
| Result | Recovery in 351 s against the 360 s target ([results](../runbooks/workload-recovery-drill.md#results)) |

The deferral of DR rehearsals and game days that take the **API** down
still holds until the budget is at least Low.
