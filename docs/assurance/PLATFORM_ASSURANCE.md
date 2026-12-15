# Platform assurance

One table for the question a reviewer, an auditor or an on-call engineer
asks first: **which capabilities have actually been shown to work, and
where is the evidence?**

The aim is to keep configuration from being mistaken for capability. A
capability that exists in code but has never been exercised is recorded
as *Implemented*, not as done.

Last reviewed: 2026-12-07, in a full document review after automatic Vault backups went live and the dead man's switch moved to healthchecks.io. Previous: 2026-11-30, after Flux, image verification and the [error budget policy](../observability/error-budget-policy.md) went live.

## States

Each capability is at the highest state it has evidence for. Each state
includes the ones before it.

| State | Meaning | Evidence required |
|---|---|---|
| **Designed** | Intended behaviour, trade-offs and limits are written down | An ADR, plan or change record |
| **Implemented** | It exists in code and is deployed | The code path, and where it runs |
| **Tested** | Automated or manual tests show the expected behaviour | Tests in CI, or a recorded test run |
| **Proven** | It worked under realistic conditions: a real failure, a game day, a drill or a real alert | A dated record with measured results |
| **Not started** | No design yet | — |
| **Boundary** | Deliberately not survivable in this lab; the limit is documented | The record of the limit |

Rules:

- No state without a link. If the evidence can't be linked, the capability
  drops to the highest state that can be.
- *Proven* needs an event, not a test suite: something failed, or was made
  to fail, and the capability did what it claims.
- A capability that has regressed since its evidence was recorded drops a
  state until it is re-verified.
- Partial results are written in the Gap column, not rounded up.

## Summary

| State | Count |
|---|---|
| Proven | 22 |
| Tested | 7 |
| Implemented | 2 |
| Designed | 1 |
| Not started | 2 |
| Boundary | 2 |
| **Total** | **36** |

## Capabilities

### Infrastructure and high availability

| Capability | State | Evidence | Gap |
|---|---|---|---|
| Reproducible provisioning (Terraform VMs, Ansible configuration) | **Proven** | The whole platform was rebuilt from the repository in the [2026-11-29 DR](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29); CI runs `terraform validate`, ansible-lint and syntax checks | The rebuild needed six fixes made during the run (T18–T23); a second clean run would confirm it. Ansible re-runs are not all `changed=0` |
| Kubernetes API through the VIP (HAProxy + keepalived) | **Proven** | [Game day 2026-11-21](../gameday/2026-11-21-api-availability.md): failover 3.6–5.3 s; two load-balancer defects found and fixed | A dead API server still gives about 16 s of partial failure (tuning recorded, not applied) |
| etcd quorum on control-plane loss | **Proven** | [Game day 2026-11-21](../gameday/2026-11-21-api-availability.md), E3: etcd leader powered off; quorum held on 2/3 | — |
| Clock synchronisation | **Proven** | [Incident 2026-11-21](../incidents/2026-11-21-clock-drift-after-host-suspend.md): fixed in `timesync`, verified after a forced power-off | Recovery after a desktop-host suspend is expected but not re-tested |
| Worker replacement | **Implemented** | `ansible/playbooks/08-replace-worker.yml`; [README](../../README.md#worker-replacement-recovery) | No recorded live run; [acceptance criteria](../testing/acceptance-criteria.md) still open |
| Physical host failure | **Boundary** | [PRB-2026-11-22: hypervisor single point of failure](../problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md) | All VMs share one host. Losing the host is a full rebuild on new hardware, not a failover |

### Networking

| Capability | State | Evidence | Gap |
|---|---|---|---|
| Cilium 1.20.4 with kube-proxy replacement; cross-node pod traffic | **Tested** | [Acceptance criteria section 3](../testing/acceptance-criteria.md#3-kubernetes-networking); recovered without re-installation in the DR | No recorded Cilium agent failure test |
| Service routing and in-cluster DNS | **Tested** (partial) | The Vault smoke test resolves `vault.kif.io` and reaches Vault from a pod ([evidence](../security/evidence/2026-11-27-vault-tokenreview-credential.md)) | ClusterIP routing and cross-namespace DNS not yet tested ([roadmap](../architecture/roadmap.md)) |
| Default-deny network policy | **Proven** | [ADR-008](../decisions/ADR-008-network-policy.md), applied by [CHG-2026-11-29](../changes/CHG-2026-11-29-network-default-deny.md). The compromised-workload drill went from 7 of 7 paths open to **CONTAINED**, with a Hubble drop for each ([evidence](../security/evidence/2026-11-29-network-default-deny.md)); the reaper, Vault smoke test and production-debug's 27 admission cases still pass | `kube-system` is open (phase 2); host traffic is not filtered; no L7 rules |
| Hubble flow visibility | **Proven** | Used as evidence and for diagnosis: a drop for each blocked path in the [default-deny evidence](../security/evidence/2026-11-29-network-default-deny.md); on 2026-11-30 it showed the image-verification webhook's dropped egress (an R2 blob host and Docker Hub), which was the cause of three failed drill checks ([CHG-2026-11-30-image-verification](../changes/CHG-2026-11-30-image-verification.md#found-during-the-change)) | Queried from inside a Cilium agent (`hubble observe`); no Hubble CLI on the host, and flows are not retained |

### Security and identity

| Capability | State | Evidence | Gap |
|---|---|---|---|
| Diagnostic access: allowlisted, expiring grants, enforced at admission, reaped in-cluster | **Proven** | production-debug [admission policy guide](https://github.com/ManuJacks/production-debug/blob/main/docs/security/admission-policy-guide.md): 27 live cases on this cluster; the reaper removed a real 5-minute grant; both passed again after the DR | — |
| Tenant namespaces: Pod Security `restricted` and quotas | **Proven** | Live rejections recorded on 2026-11-30: a privileged pod refused by Pod Security `restricted`, and a team's allow-all NetworkPolicy refused by `kif-tenant-guard`, in every tenant ([evidence](../security/evidence/2026-11-30-golden-path-onboarding.md)); `tests/test_tenant_namespaces.py` | `TenantQuotaNearlyFull` has not fired on a real tenant |
| Vault for secrets, with Kubernetes auth and short-lived tokens | **Proven** | [Vault validation results](../security/VAULT_VALIDATION_RESULTS.md): 13/13 with evidence, including a login 43 h after configuration; passed again after the DR | — |
| Vault backup and restore | **Proven** | [Restore drill](../runbooks/vault-restore-drill.md#results); restored from the USB snapshot in the DR. Since 2026-12-07, automatic encrypted backups every 6 hours to the host and the USB disk ([CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md)): the host cannot decrypt them, and the backup credential cannot read secrets (V2, V3) | No automatic backup restored yet (V4, due 2026-12-19). All copies are in one place (see Recovery) |
| Vault survives a restart without a human (auto-unseal) | **Designed** | [CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md): planned, **deferred** 2026-11-30 (needs a cloud KMS account, not wanted for now). [ADR-009](../decisions/ADR-009-vault-availability.md) accepts one node | Any restart seals Vault until 3 of 5 shares are entered; `VaultSealed` notifies |
| Vault high availability | **Boundary** | [ADR-009](../decisions/ADR-009-vault-availability.md): one node, single point of failure accepted by the owner 2026-12-06 (memory for one Vault, one host, one operator) | A Vault restart or host loss stops new Vault logins until the operator unseals or restores. Not production ready in this respect |
| Kubernetes API audit logging | **Proven** | [CHG-2026-11-27](../changes/CHG-2026-11-27-apiserver-audit.md) and [evidence](../security/evidence/2026-11-27-apiserver-audit.md): grant, revoke, allowed and denied reads attributed; re-applied in the DR | Logs stay on each control plane; no central collection |
| Secrets kept out of Git | **Proven** | The [CI secret scan](../../.github/workflows/ci.yml) (gitleaks) runs on every push. On 2026-11-28 it flagged a key fingerprint, which was reviewed and allowed with a scoped [`.gitleaksignore`](../../.gitleaksignore) entry | — |
| Software supply chain (image scanning, SBOM, signatures) | **Proven** | [ADR-012](../decisions/ADR-012-image-verification.md), [CHG-2026-11-30-image-verification](../changes/CHG-2026-11-30-image-verification.md): tenant images pinned by digest; CI verifies signatures and scans (negative test: tag, unsigned and vulnerable images all fail). **Enforced** since 2026-11-30 12:46Z: the drill rejects an unsigned image and a real signature from the wrong signer, in every tenant | Platform namespaces not verified. No SBOM check at admission. CI scans, but running images are not rescanned when new CVEs appear. production-debug v0.5.2 is vulnerable (SC-1, until 2027-01-15) |

### Observability

| Capability | State | Evidence | Gap |
|---|---|---|---|
| API availability SLO (99% of awake time) with burn-rate alerts | **Proven** | [Alert review 2026-11-22](../monitoring/alert-reviews/2026-11-22.md): real firings reviewed, leading to [CHG-2026-11-22](../changes/CHG-2026-11-22-burn-rate-data-guard.md); re-based on measured awake time in [CHG-2026-11-30](../changes/CHG-2026-11-30-realistic-error-budget.md) | Measures the API only; tenant workloads have no SLO |
| Error budget policy that changes decisions | **Proven** | [Policy](../observability/error-budget-policy.md#decisions-made-under-this-policy): budget exhausted 2026-11-30 (−21.5 min, DR undeclared); freeze applied, kube-system phase 2 and drills deferred, image verification started in warn mode | One owner decides and approves; the freeze is self-enforced |
| Workload health (kube-state-metrics) | **Proven** | [Alert review 2026-11-22](../monitoring/alert-reviews/2026-11-22.md): `KubeDeploymentReplicasUnavailable` fired on a real deployment | — |
| Backup RPO and drill monitoring | **Tested** | `promtool` rule tests in CI; [monitoring KPIs](../monitoring/README.md) | The RPO alert fired for real from 2026-11-25 to 11-28, but on a frozen *measurement*: the collector had stopped, and the page claimed a breach it could not see. Nobody acted for 70 hours ([INC-2026-11-25](../incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)). It now pages "RPO unknown" instead ([CHG-2026-12-05-rpo-unknown](../changes/CHG-2026-12-05-rpo-unknown.md)) |
| Alert delivery (Alertmanager to ntfy) | **Tested** | End-to-end injection test ([monitoring](../monitoring/README.md)) | ntfy is best-effort, with no escalation |
| Detecting that monitoring itself has failed | **Implemented** | [CHG-2026-12-05-dead-mans-switch](../changes/CHG-2026-12-05-dead-mans-switch.md): live since 2026-12-05; a stopped Alertmanager paged the phone (T5). But GitHub runs its checker only every 6 to 8.5 hours, so detection can take about 9 hours. [CHG-2026-12-07](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md) moves the check to healthchecks.io (35 minutes after the last heartbeat); built, not yet applied | Becomes Tested when H4 and H5 of CHG-2026-12-07 pass. Both external services are best-effort; about 1 night in 200 may bring a false page (a race at suspend) |
| Central log collection | **Not started** | — | Memory headroom (about 2 GiB on the host) limits options |
| Distributed tracing | **Not started** | — | No workload emits traces yet; no use case |

### Recovery

| Capability | State | Evidence | Gap |
|---|---|---|---|
| Hourly etcd snapshots with the cluster PKI encrypted alongside | **Proven** | Used in the [2026-11-29 DR](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29): measured RPO 14 min 33 s against a 1 h target | — |
| Full-platform disaster recovery | **Proven** | [DR results 2026-11-29](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29): from "go", API 50 min, Vault 60 min (targets 2 h and 3 h); compared object by object with the state before | Includes fixing seven defects (T18–T24) mid-run |
| Backups separated from the primary failure domain | **Tested** (partial) | Vault snapshot, DR key and host PKI on a USB disk; the [DR](../dr/DR-PLAN-full-platform.md#9-results-2026-11-29) restored from it. Automatic Vault backups are copied to the same disk and checked | One disk only ([finding T12](../dr/DR-PLAN-full-platform.md#8-tabletop-findings-2026-11-27)); etcd snapshots stay on the same host |

### Change and delivery

| Capability | State | Evidence | Gap |
|---|---|---|---|
| CI validation on every change | **Proven** | [GitHub Actions](../../.github/workflows/ci.yml): lint, playbook syntax, Terraform, ShellCheck, pytest, Prometheus and Alertmanager tests, image supply chain, secret scan and a change-record check, on every push and pull request; 7 of these are required on `main` | — |
| Recorded changes with review | **Proven** | [docs/changes](../changes/): risk, backout and test plan, with a post-implementation review (e.g. [CHG-2026-11-27](../changes/CHG-2026-11-27-apiserver-audit.md)) | Since 2026-12-05 CI fails a pull request that changes platform code without a change record ([GOVERNANCE_MODEL](../../GOVERNANCE_MODEL.md)); approval itself is still a person, not a tool gate. Scripts outside `scripts/dr/` are not covered by that check |
| Golden-path tenant onboarding: one request generates namespace, quota, RBAC, network policy, Vault role and alerts | **Proven** | [ADR-010](../decisions/ADR-010-golden-path-onboarding.md), applied by [CHG-2026-11-30](../changes/CHG-2026-11-30-golden-path-onboarding.md). New tenant `app-team-c` **ONBOARDED** by `scripts/drills/tenant-onboarding.sh`: Pod Security, quota, team RBAC, network containment and Vault (own path allowed, other tenant 403) ([evidence](../security/evidence/2026-11-30-golden-path-onboarding.md)); the generator is checked in CI | Team access proven by impersonation only: no team client certificates are issued yet. Applied by hand until Flux |
| GitOps reconciliation and drift detection | **Proven** | [CHG-2026-11-30-flux-gitops](../changes/CHG-2026-11-30-flux-gitops.md): Flux applies admission, network policy and tenants from `main`. `scripts/drills/gitops-drift.sh` changed a quota and deleted a RoleBinding and the admission guard binding: all put back by the scheduled run in 219–239 s, without forcing a reconcile | Kubernetes objects only: Ansible, Terraform, monitoring and Vault are still applied by hand. No alert yet if a Kustomization stays failed (no notification-controller) |
| Separation of duties enforced by tooling | **Tested** | [CHG-2026-11-30-branch-protection](../changes/CHG-2026-11-30-branch-protection.md): `main` needs a pull request and green CI in both repositories, enforced for administrators; a direct push was rejected (GH006) | One maintainer: 0 required approvals, so no second reviewer. Vault and host steps use personal credentials outside GitHub |

### Financial workload

| Capability | State | Evidence | Gap |
|---|---|---|---|
| Reference transaction workload (idempotency, durability, audit history) | **Tested** (in CI, not deployed) | [CHG-2026-12-05-reference-ledger](../changes/CHG-2026-12-05-reference-ledger.md): `tests/test_ledger.py`, including 400 concurrent transfers across a `kill -9` with no transfer lost or doubled; `scripts/ledger-smoke.sh` runs the image under the manifest's restrictions | Not on the cluster: no StorageClass ([ADR-013](../decisions/ADR-013-tenant-persistent-storage.md): local-path accepted, not installed) and no signed release. Process crash only, not power loss. The hash chain detects tampering; it does not prevent it |

## Next, in order

These come from the gaps above and fit the host's memory headroom:

1. Default-deny network policy for `kube-system` (phase 2 of
   [ADR-008](../decisions/ADR-008-network-policy.md)). Backing out is now a
   revert, but it is **deferred by the
   [error budget policy](../observability/error-budget-policy.md#decisions-made-under-this-policy)**
   until the budget is at least Low.
2. Release production-debug v0.5.3 with current tool versions and base
   before exemption SC-1 ends (renewed to 2027-01-15; the running v0.5.2 has
   22 critical and 480 high fixed vulnerabilities, mostly in bundled tools).
3. An alert when a Flux Kustomization stays not Ready (kube-state-metrics
   custom resource metrics, no extra controller).

Done: Cilium default deny for every namespace but `kube-system`
([CHG-2026-11-29](../changes/CHG-2026-11-29-network-default-deny.md));
golden-path onboarding ([CHG-2026-11-30](../changes/CHG-2026-11-30-golden-path-onboarding.md));
Flux ([CHG-2026-11-30](../changes/CHG-2026-11-30-flux-gitops.md));
branch protection ([CHG-2026-11-30](../changes/CHG-2026-11-30-branch-protection.md));
image verification, enforced ([CHG-2026-11-30](../changes/CHG-2026-11-30-image-verification.md));
error budget policy ([CHG-2026-11-30](../changes/CHG-2026-11-30-realistic-error-budget.md)).

Done since: the external dead man's switch
([CHG-2026-12-05](../changes/CHG-2026-12-05-dead-mans-switch.md), moving to
healthchecks.io in [CHG-2026-12-07](../changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md))
and automatic Vault backups
([CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md)).

Deferred: Vault auto-unseal
([CHG-2026-11-29](../changes/CHG-2026-11-29-vault-auto-unseal.md)), until a
cloud KMS account is acceptable. Vault high availability is a boundary, not
deferred work ([ADR-009](../decisions/ADR-009-vault-availability.md)).

## Keeping this current

- Update this table in the same pull request as the evidence that changes a state.
- Re-review after every game day, DR or incident, and record the date at the top.
- If a regression is found, lower the state first, then fix.
