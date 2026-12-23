# Financial Services Platform Roadmap

## Purpose

Build a reproducible, highly available Kubernetes platform that
demonstrates the engineering controls, operational resilience and
evidence practices expected in a financial-services environment.

This is an engineering reference implementation, not a claim of
regulatory compliance or a production banking platform.

## Delivery principles

- Design controls into the platform rather than document them afterward.
- Make security, resilience and change governance testable.
- Preserve traceability from approved change to deployed state.
- Record evidence for both successful operation and failure recovery.
- Distinguish simulated infrastructure boundaries from real failure domains.

## Roadmap

Ticked items have evidence linked from the
[platform assurance](../assurance/PLATFORM_ASSURANCE.md) table, which is the
authoritative status (last reviewed 2026-12-07).

### 1. Infrastructure foundation

- [x] Provision infrastructure reproducibly through Terraform.
- [x] Apply repeatable VM configuration through Ansible.
- [x] Provision isolated Multipass network zones.
- [x] Provision three control-plane and two worker VMs.
- [x] Deploy dedicated HAProxy load balancers.
- [x] Validate Keepalived VIP failover.
- [x] Document infrastructure recovery procedures.

### 2. Highly available Kubernetes

- [x] Bootstrap three control-plane nodes with stacked etcd.
- [x] Join two worker nodes.
- [x] Route the Kubernetes API through the load-balancer VIP.
- [x] Validate control-plane and etcd health.
- [x] Test control-plane failure and recovery.

### 3. Networking and traffic control

- [x] Deploy Cilium with eBPF kube-proxy replacement.
- [x] Validate pod-to-pod and cross-node connectivity.
- [ ] Validate Kubernetes Service routing and DNS.
- [x] Implement default-deny network policies (every namespace but `kube-system`; phase 2 deferred by the error budget policy).
- [x] Introduce Hubble for network flow visibility.
- [ ] Test network component failure and recovery.

#### Next milestone: Kubernetes Service routing and DNS

- [ ] Deploy a temporary test workload and ClusterIP Service.
- [ ] Verify Service endpoints and cross-node connectivity.
- [ ] Verify in-cluster DNS resolution, including cross-namespace lookups.
- [ ] Capture Cilium and Hubble evidence where available.
- [ ] Test Service and DNS recovery after relevant component restarts.
- [ ] Record results in acceptance criteria and the networking runbook.

**Starting state:** Cilium 1.20.4 is deployed with kube-proxy
replacement. All five nodes are Ready, CoreDNS is Running, and
bidirectional cross-node pod HTTP connectivity is validated.

**Constraints:** Do not change the CNI architecture or introduce
additional networking components for this milestone. Validate
the existing deployment first.

### 4. Observability and operations

- [ ] Establish centralized log collection.
- [x] Deploy Prometheus and Alertmanager.
- [x] Deploy Grafana, Node Exporter and kube-state-metrics.
- [x] Monitor control-plane, node, workload and critical service health.
- [x] Define actionable alerts, severity and response expectations.
- [x] Create operational dashboards and incident runbooks.
- [x] Document observability limitations and monitoring failure modes.

### 5. Security foundation

- [x] Define least-privilege Kubernetes RBAC (tenant `edit` plus the admission guard; expiring diagnostic grants).
- [x] Separate platform administration from workload identities (per-tenant service account `app`, team groups, Vault roles bound to one service account).
- [x] Establish secret handling and rotation practices.
- [x] Enforce workload security standards (Pod Security `restricted` in tenant namespaces).
- [x] Scan container images (CI gate for every tenant image; dependencies not yet).
- [ ] Generate and retain software bills of materials.
- [x] Establish image provenance and deployment verification (signatures enforced at admission in tenant namespaces; platform namespaces not yet).

### 6. Financial-services control practices

- [ ] Protect audit logs through documented retention and access controls.
- [ ] Map relevant OSFI guidance to demonstrable engineering controls.
- [x] Establish auditable change approval and production promotion (change records, protected `main`, Flux applies only `main`).
- [ ] Demonstrate separation of duties.
- [x] Enable and protect Kubernetes audit evidence.
- [ ] Record deployment identity, approval and release history.
- [x] Document third-party and software supply-chain risks (ADR-012, exemption SC-1).
- [ ] Define evidence retention and access expectations.

### 7. Resilience and disaster recovery

- [x] Define workload recovery objectives (RTO and RPO) (workload recovery ≤ 6 min, [KPI 5](../monitoring/README.md#recovery-kpis); first drill 2026-12-23: 351 s, met with 9 s to spare; one run, not yet a trend).
- [x] Back up etcd and document backup protection.
- [ ] Back up required application and platform state (etcd hourly; Vault every 6 hours since 2026-12-07; no tenant data yet, as no tenant has storage).
- [x] Demonstrate restoration from backup.
- [ ] Test node, control-plane and networking failures.
- [x] Record recovery times, data integrity and remaining limitations.

### 8. Financial reference workload

Built and tested in CI on 2026-12-05
([CHG-2026-12-05-reference-ledger](../changes/CHG-2026-12-05-reference-ledger.md)).
The ticks below are CI evidence, not cluster evidence.

- [ ] Deploy a representative transaction-processing service. Blocked on
      storage ([ADR-013](../decisions/ADR-013-tenant-persistent-storage.md),
      local-path accepted, not installed), a signed release, and the error budget freeze.
- [x] Demonstrate idempotent request handling.
- [x] Prevent duplicate transaction processing.
- [x] Preserve committed transaction integrity during retries and failures
      (a process crash; not power loss).
- [x] Demonstrate auditable transaction history (tamper-evident, not
      tamper-proof).
- [ ] Apply sensitive-data logging and access controls.

### 9. Evidence and operational handover

- [x] Maintain architecture diagrams and decision records.
- [ ] Publish reproducible build and deployment instructions.
- [x] Maintain failure-injection and recovery test results.
- [x] Document known limitations and outstanding risks.
- [x] Provide runbooks for common operational scenarios.
- [x] Link validation evidence to acceptance criteria.

### 10. CI/CD and platform lifecycle automation

**Status: Partly done.** CI validation runs on GitHub Actions with protected branches and 7 required checks; Flux pulls Kubernetes objects from `main` ([ADR-011](../decisions/ADR-011-gitops-flux.md)). Deployment from CI stays deferred ([ADR-005](../decisions/ADR-005-github-actions-orchestration.md)): the repository is public, so no self-hosted runner.

- [x] Introduce GitHub Actions as the controlled workflow orchestration layer (validation only; [ADR-005](../decisions/ADR-005-github-actions-orchestration.md)).
- [ ] Implement Terraform plan and approval-gated apply workflows.
- [ ] Implement Ansible host configuration and platform deployment workflows.
- [ ] Automate Helm-based Cilium installation and configuration.
- [ ] Automate controlled Kubernetes control-plane and worker expansion.
- [ ] Implement automated platform health and acceptance validation.
- [ ] Introduce a secured self-hosted runner for access to the private Multipass network.
- [ ] Enforce protected branches, workflow permissions and deployment approvals (protected branches and read-only workflow permissions done; no deployment approvals while nothing deploys from CI).
- [ ] Protect deployment credentials and prevent secrets from entering logs or artifacts.
- [ ] Retain workflow execution history and deployment evidence.
- [x] Evaluate Flux for continuous reconciliation of Kubernetes workloads, complementary to CI/CD orchestration (adopted, ADR-011).

## External control references

The implementation will consider relevant guidance, including:

- OSFI B-13: Technology and Cyber Risk Management.
- OSFI B-10: Third-Party Risk Management.
- OSFI E-21: Operational Risk Management and Resilience.

These references inform design and control mapping. Implementing
selected technical controls does not establish regulatory compliance.

## Scope boundaries

The initial implementation runs on one physical host. Multipass
network zones simulate segmentation and fault separation; they
are not independent physical availability zones.

The financial reference workload demonstrates platform controls
and transaction-processing concepts. It is not a real financial
system and will not process real customer data or money.
