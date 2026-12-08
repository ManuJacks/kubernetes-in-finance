# Kubernetes in Finance

[![CI](https://github.com/ManuJacks/kubernetes-in-finance/actions/workflows/ci.yml/badge.svg)](https://github.com/ManuJacks/kubernetes-in-finance/actions/workflows/ci.yml)

**What does it take to run Kubernetes where an outage or lost data has a regulator attached?**

In financial services, "highly available" isn't a diagram; it's a number you
can defend. How long can the API be down? How much data can be lost? How fast
can you recover, and how do you *know*?

This project builds a highly available Kubernetes platform (three control
planes, a keepalived and HAProxy API VIP, Cilium; provisioned with Terraform
and Ansible) and answers those questions with evidence rather than
assumption:

- **Break it on purpose and measure.** Failover times come from game-day
  experiments, not vendor claims.
- **Set objectives from measurements.** A 99% API availability SLO on the
  hours the host is awake, with an [error budget policy](docs/observability/error-budget-policy.md) that freezes changes when it is spent, a
  1-hour RPO and recovery-time targets, monitored continuously or proven by drills.
  Targets not yet demonstrated are labelled as such.
- **Fix causes, in code.** Real incidents are written up with their root
  causes, fixed in Ansible and re-verified against the failure that exposed
  them.

It is a lab platform, not a production deployment; the limitations are listed
[below](#project-status-and-limitations).

### How this was built

I designed and run this platform alone. Much of the code and documentation
was written with an AI assistant (Claude), working under my direction. What
that means in practice:

- **The decisions are mine.** The constraints that shaped the design came
  from me: one Vault node, because the host has memory for one and there is
  one operator ([ADR-009](docs/decisions/ADR-009-vault-availability.md));
  automatic backups to limit that risk; the memory reserve kept for desktop
  apps, with VMs capped ([capacity model](docs/architecture/capacity-model.md));
  healthchecks.io once GitHub's scheduler was measured running every 6 to
  8.5 hours instead of 10 minutes
  ([CHG-2026-12-07](docs/changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)).
- **Every live change is mine.** Playbooks, Vault configuration, sudo steps
  and secrets are run by me. The assistant prepares them in a change record
  and does not run them.
- **AI work is checked, not trusted.** Every change goes through a pull
  request with 7 required CI checks and is merged only when I say so. Claims
  are accepted on evidence: the backup credential's least privilege was
  marked as passed only after the login that ran the check was proven
  (test V3 in [CHG-2026-12-06](docs/changes/CHG-2026-12-06-vault-automatic-backups.md)).
- **Where it went wrong, it is recorded**, including the assistant's own
  defects, such as a playbook that tried sudo when it shouldn't have
  (same change record, "Defects found during implementation").

**Where things stand:** the [platform assurance](docs/assurance/PLATFORM_ASSURANCE.md)
table gives every capability a state (Designed, Implemented, Tested or
Proven) and links its evidence. As of 2026-12-07: 22 proven, 7 tested,
2 implemented, 1 designed, 2 not started, and two documented boundaries.

### Evidence

| What | Result |
|---|---|
| [Full-platform DR 2026-11-29](docs/dr/DR-PLAN-full-platform.md#9-results-2026-11-29) | Every VM, the load balancers and Vault destroyed and rebuilt from backups. API back in 50 min, Vault in 60 min (targets 2 h and 3 h); 14.5 min of data lost (target 1 h). The rebuilt platform matched the original object by object, with the same cluster CA. Seven defects found live and fixed |
| [Vault validation](docs/security/VAULT_VALIDATION_RESULTS.md) | 16/16 controls passed with linked evidence: Kubernetes auth with 15-minute tokens, allowed and denied paths, audit records, an encrypted backup, a timed restore drill, and automatic backups every 6 hours that the host cannot read |
| [Kubernetes API audit logging](docs/changes/CHG-2026-11-27-apiserver-audit.md) | Grants, revokes and the diagnostic identity's reads recorded and attributed, with no Secret bodies; rolled out one control plane at a time |
| [Game day 2026-11-21](docs/gameday/2026-11-21-api-availability.md) | API availability measured through VIP and control-plane failures; found and fixed two latent load-balancer defects that turned a 3.6 s failover into a ~37 s outage |
| [Incident: clock drift after host suspend](docs/incidents/2026-11-21-clock-drift-after-host-suspend.md) | Clocks up to 4.5 h apart caused intermittent API 401s; an API server ran outside kubelet control for three days. Root-caused, fixed in code, verified live |
| [Incident: etcd cross-zone NAT](docs/incidents/2026-11-05-etcd-cross-zone-nat.md) | etcd peer TLS failures caused by source NAT between zones |
| [Incidents 2026-11-22](docs/incidents/INC-2026-11-22-api-outage-multipassd.md) | An API outage after the hypervisor daemon crashed, and a [worker out of memory](docs/incidents/INC-2026-11-22-worker2-memory-exhaustion.md); with [problem records](docs/problems/) for the causes underneath |
| [Incident: host memory exhaustion 2026-12-01](docs/incidents/INC-2026-12-01-host-memory-exhaustion.md) | The lab host ran out of memory and was reset; the platform was down 7 h 47 min and spent about 103 minutes of the error budget. Found four days later in an error budget review, so change and incident records are now tested for stating the budget |
| [Monitoring: SLO, RPO and RTO evidence](docs/monitoring/README.md) | Prometheus, Grafana and Alertmanager outside the cluster: nine recovery KPIs (1 h RPO from hourly backups, per-node backup success, weekly timed restore drills, a 99% API availability SLO on awake time with burn-rate alerts and an [error budget policy](docs/observability/error-budget-policy.md), MTTD ≤ 5 min). Alerts delivered to ntfy, verified end to end. Rules and routing unit-tested in CI. Also measured: production-debug incident sessions against their SLOs, and failing CI builds |
| [CI detection gap closed 2026-12-05](docs/changes/CHG-2026-12-05-ci-detection.md) | A registry fault that broke every Jenkins build raised no alert. With build-result and short-lived-pod alerts, the same fault was detected in 2m24s, and fault to recovery fell from 11m53s to 4m05s |
| [Reference ledger](docs/changes/CHG-2026-12-05-reference-ledger.md) (CI only, not deployed) | A transfer service with idempotency keys and a hash-chained audit log. Killed with `kill -9` mid-load under 8 concurrent clients: 400 transfers, none lost or doubled, the total conserved, the audit chain intact. Not on the cluster until it has storage ([ADR-013](docs/decisions/ADR-013-tenant-persistent-storage.md): accepted, not installed) |
| [Alert review 2026-12-05](docs/monitoring/alert-reviews/2026-12-05.md) | Found that the etcd backup collector had been silent for 70 hours while a page claimed an RPO breach it could not see ([INC-2026-11-25](docs/incidents/INC-2026-11-25-etcd-backup-monitoring-blind.md)). The alert now pages "RPO unknown" instead, and the same lesson shaped the Vault backup alerts |
| [Acceptance criteria](docs/testing/acceptance-criteria.md) | Each ticked item links to its evidence; unproven items stay open |

## Architecture

- **Multipass:** local virtual machines and simulated network zones.
- **Terraform:** virtual machine lifecycle.
- **Ansible:** operating system, Kubernetes, load-balancer, Vault host and
  monitoring configuration.
- **Kubernetes v1.36.6 (kubeadm):** three control planes with stacked etcd,
  two workers.
- **HAProxy and keepalived:** the API endpoint, behind a VRRP virtual IP.
- **Cilium 1.20.4:** networking with kube-proxy replacement; Hubble deployed.
- **HashiCorp Vault 2.2.2:** outside the cluster on the host, Raft storage,
  Kubernetes auth for workloads; one node by decision
  ([ADR-009](docs/decisions/ADR-009-vault-availability.md)), backed up
  automatically every 6 hours, encrypted.
- **Prometheus, Alertmanager and Grafana:** outside the cluster on the host,
  alerting to ntfy. An external dead man's switch pages if they go silent.
- **Flux 2.9 (source and kustomize controllers):** applies admission,
  network policy, tenants and image verification from `main`, and puts
  back hand edits ([ADR-011](docs/decisions/ADR-011-gitops-flux.md)).
- **sigstore policy-controller:** tenant namespaces may run only images
  with a trusted signature, pinned by digest; enforced
  ([ADR-012](docs/decisions/ADR-012-image-verification.md)).

### Topology

Three control-plane nodes and two worker nodes across three logical network
zones, supported by two load-balancer VMs. HAProxy forwards Kubernetes API
traffic to the control-plane nodes. Keepalived manages the shared API virtual
IP (10.97.3.100) using VRRP.

All virtual machines share one physical Linux host. The zones help explore
placement and failure-domain concepts; they are not independent physical
availability zones.

Both load balancers are configured through Ansible. API availability
through the VIP has been measured under load-balancer and control-plane
failures ([game day](docs/gameday/2026-11-21-api-availability.md)), and the
whole platform has been rebuilt from backups
([DR](docs/dr/DR-PLAN-full-platform.md#9-results-2026-11-29)).

See the [Platform Architecture Overview](docs/architecture/overview.md).

## Engineering Workstreams

| Area | Focus |
|---|---|
| Infrastructure | Repeatable provisioning and configuration |
| Kubernetes and HA | Cluster lifecycle, API availability and failure testing |
| Security | Least privilege, trust boundaries and secrets |
| Delivery | Controlled changes and GitOps reconciliation |
| Observability | Metrics, alerting and operational visibility |
| Recovery | Failure scenarios, recovery procedures and evidence |
| Governance | Architecture decisions, acceptance criteria and traceability |
| AI-assisted engineering | Human authorization and evidence-based validation |

## Architecture Decision Records

| Decision | Document |
|---|---|
| Infrastructure environment | [ADR-001: Multipass](docs/decisions/ADR-001-multipass.md) (accepted) |
| Infrastructure automation | [ADR-002: Terraform and Ansible](docs/decisions/ADR-002-terraform-ansible.md) (accepted) |
| Kubernetes bootstrap | [ADR-003: Kubernetes Bootstrap](docs/decisions/ADR-003-kubernetes-bootstrap.md) |
| Networking | [ADR-004: Networking](docs/decisions/ADR-004-networking.md) |
| CI orchestration | [ADR-005: GitHub Actions](docs/decisions/ADR-005-github-actions-orchestration.md) |
| Alerting | [ADR-006: Alerting policy](docs/decisions/ADR-006-alerting-policy.md) (accepted) |
| Secrets management | [ADR-007: External Vault](docs/decisions/ADR-007-external-vault-secrets-management.md) |
| Network policy | [ADR-008: Default deny with Cilium](docs/decisions/ADR-008-network-policy.md) (accepted) |
| Vault availability | [ADR-009: One node, single point of failure accepted](docs/decisions/ADR-009-vault-availability.md) (accepted; auto-unseal deferred, [CHG-2026-11-29](docs/changes/CHG-2026-11-29-vault-auto-unseal.md)) |
| Tenant onboarding | [ADR-010: Golden-path onboarding](docs/decisions/ADR-010-golden-path-onboarding.md) (accepted) |
| GitOps | [ADR-011: Flux applies the platform from `main`](docs/decisions/ADR-011-gitops-flux.md) (accepted) |
| Image supply chain | [ADR-012: Signed images only, by digest](docs/decisions/ADR-012-image-verification.md) (accepted; enforced) |
| Tenant persistent storage | [ADR-013: Storage for stateful tenants](docs/decisions/ADR-013-tenant-persistent-storage.md) (**accepted**: local-path, not installed yet) |

## Engineering Standards and Governance

- [Architecture Principles](ARCHITECTURE_PRINCIPLES.md)
- [Project Charter](PROJECT_CHARTER.md)
- [Governance Model](GOVERNANCE_MODEL.md)
- [Platform Assurance](docs/assurance/PLATFORM_ASSURANCE.md)
- [Acceptance Criteria](docs/testing/acceptance-criteria.md)
- [Change records](docs/changes/)
- [Disaster recovery plan](docs/dr/DR-PLAN-full-platform.md)
- [Error Budget Policy](docs/observability/error-budget-policy.md)
- [Observability Strategy](docs/observability/strategy.md)
- [Alerting Policy](docs/observability/alerting-policy.md)
- [AI Engineering Governance](docs/ai-engineering/AI_ENGINEERING_GOVERNANCE.md)

## Getting Started

### Prerequisites

Linux host, Multipass, Terraform 1.6+, Ansible, SSH client and key pair.

### Provision virtual machines

From the repository root:

```bash
cd terraform
terraform init
terraform validate
terraform plan
```

Review the plan before running `terraform apply`. Terraform manages five
Kubernetes VMs through the Multipass provisioning script. The two existing
load balancers are recorded in Terraform configuration but are not managed
through its VM lifecycle. Additional load-balancer provisioning requires
an explicit configuration request.

### Configure Ansible

Return to the repository root and create a local inventory:

```bash
cd ..
cp ansible/inventory/hosts.example.yml ansible/inventory/hosts.yml
```

Replace the example addresses with actual VM addresses and configure the
SSH private-key path. The local `hosts.yml` is excluded from version control.

### Validate connectivity and playbook syntax

From the repository root:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible -i ansible/inventory/hosts.yml kubernetes -m ping
```

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/01-common.yml --syntax-check
```

The common playbook prepares the nodes. The load-balancer playbook configures
HAProxy and Keepalived on the existing load-balancer VMs:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/02-load-balancers.yml
```

**Destructive operation warning:** `terraform destroy` deletes the five
Terraform-managed VMs through the Multipass provisioning script. Review
Terraform actions carefully before applying or destroying infrastructure.

## Project Status and Limitations

This is an evolving reference architecture. Capabilities are not considered
implemented or validated until supported by implementation evidence and
documented testing. This project does not claim production readiness or
regulatory compliance.

- **One physical host.** All VMs share it, so the Multipass zones simulate
  separation but are not physical availability zones. Losing the host is a
  rebuild on new hardware, not a failover
  ([problem record](docs/problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md)).
- **Memory is the main constraint.** The VMs are capped at 10.5 GiB and the
  rest is kept for the host's services and desktop apps
  ([capacity model](docs/architecture/capacity-model.md)), which rules out
  in-cluster monitoring and heavier add-ons for now. earlyoom kills desktop
  apps, never the VMs, if memory runs out.
- **`kube-system` has no network policy yet.** Every other namespace is
  default deny ([ADR-008](docs/decisions/ADR-008-network-policy.md)); the
  platform namespace and host traffic are a later phase.
- **GitOps covers the Kubernetes objects only.** Flux applies admission,
  network policy, tenants and image verification from `main` and puts back hand edits
  ([CHG-2026-11-30](docs/changes/CHG-2026-11-30-flux-gitops.md)). Ansible,
  Terraform, monitoring and Vault are still applied by the operator.
- **Vault is one node, a single point of failure by decision**
  ([ADR-009](docs/decisions/ADR-009-vault-availability.md)), and needs a
  person to unseal it after any restart. Auto-unseal is deferred: it needs a
  cloud KMS account
  ([CHG-2026-11-29](docs/changes/CHG-2026-11-29-vault-auto-unseal.md)).
  Automatic backups every 6 hours limit data loss to 6 hours.
- **Monitoring runs on the same host.** An external dead man's switch pages
  if the host's heartbeat stops
  ([CHG-2026-12-05](docs/changes/CHG-2026-12-05-dead-mans-switch.md)), but
  its GitHub checker runs only every few hours; healthchecks.io takes over
  ([CHG-2026-12-07](docs/changes/CHG-2026-12-07-dead-mans-switch-healthchecks.md)).
  Alerts go to ntfy, a best-effort push service, not a paging system with
  escalation.
- **Image verification covers tenant namespaces only.** Platform
  namespaces (kube-system, flux-system, cosign-system, debug-system) are not
  verified at admission ([ADR-012](docs/decisions/ADR-012-image-verification.md)).
- **The API error budget is spent**: first by the undeclared DR
  (2026-11-29), then by the host memory exhaustion of 2026-12-01; −96.5
  minutes on 2026-12-07. The
  [error budget policy](docs/observability/error-budget-policy.md)'s freeze
  applies: no drills and no changes on the API path until it recovers, not
  before about 2026-12-29.
- **Backups:** etcd snapshots are kept on the host (outside the VMs). Vault
  is backed up every 6 hours to the host and the USB disk. The Vault
  snapshots, the DR key and the host PKI are on that one USB disk, with no
  second off-site copy yet.
- **API failover:** costs 3.6–5.3 s; a dead API server causes about 16 s of
  partial failure until HAProxy removes it (tuning recorded, not applied).
- Local testing does not establish cloud-scale networking or resilience.

## Worker replacement recovery

Terraform provisions the VM, Multipass assigns its DHCP address, the Ansible
baseline installs compatible runtime/Kubernetes packages, and kubeadm join
establishes Kubernetes membership. These are separate identities and checks.

Before recovery, verify `multipass info`, the worker's current address, SSH
access, control-plane/worker versions, assigned pods, and Cilium state. Update
the ignored `ansible/inventory/hosts.yml` with the observed address; do not
reuse an old DHCP address by assumption. The VM bootstrap installs only the
existing public key (`~/.ssh/id_ed25519_k8s_finance_ansible.pub`); the private
key remains on the operator host. Set `K8S_FINANCE_SSH_PUBLIC_KEY` only when
the public key is stored elsewhere.

Run the safe baseline first:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/01-common.yml --limit tf-ha-worker2
```

If the replacement has no local `/etc/kubernetes/kubelet.conf` but the old
Node object remains, inspect its pods and persistent-storage implications. Only
after explicit human approval run the narrowly targeted replacement workflow:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/08-replace-worker.yml \
  -e replacement_worker=tf-ha-worker2 \
  -e replacement_confirmation=REMOVE_STALE_NODE
```

This removes only the selected stale Node, never drains or deletes workloads,
and stops on ambiguity. It uses a short-lived, hidden bootstrap token, revokes
it after joining, and waits for the Node to become Ready. Healthy workers are
not reset or rejoined by either join playbook. Verify Cilium pods, node
readiness, scheduling, and application networking afterward. Stop and
investigate on any version mismatch, unexpected workload, failed readiness, or
token-cleanup error. Multipass zones remain simulated failure domains on one
physical host, not independent availability zones.

## Clock synchronisation and static-pod recovery

All hosts run chrony through the `timesync` role (part of `01-common.yml`
and `02-load-balancers.yml`). The role allows chrony to step large offsets
at any time, because a desktop-host suspend pauses every VM and the Ubuntu
default only permits stepping at startup. It fails the play if a host is
more than 0.5 s from NTP. See
[the 2026-11-21 incident](docs/incidents/2026-11-21-clock-drift-after-host-suspend.md).

To correct and verify a running cluster one host at a time (preview first
with `--check --diff`):

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/11-time-sync.yml
```

If a control-plane static pod shows `CreateContainerError` with
`failed to reserve container name ... is reserved for ...` while its
container is running, recover it without stopping the container:

```bash
ANSIBLE_CONFIG=ansible/ansible.cfg ansible-playbook -i ansible/inventory/hosts.yml ansible/playbooks/12-recover-static-pod.yml \
  -e recover_target=tf-ha-control2 -e recover_component=kube-apiserver
```

The playbook refuses to act unless that exact condition is present.

## Cluster administrator identity

Administrators authenticate as members of the group `kif:platform-admins`,
which is bound to `cluster-admin`. kubeadm's default admin group,
`kubeadm:cluster-admins`, is deliberately left **unbound**. Kubernetes cannot
revoke a single client certificate, so the platform keeps admin rights on a
group it controls; a certificate in kubeadm's default group carries no
rights.

kubeadm puts that default back, so check after each of these:

| Operation | What kubeadm does |
|---|---|
| `kubeadm init` (playbook 03; playbook 17, control-plane restore) and `kubeadm upgrade` | Re-creates the `kubeadm:cluster-admins` binding |
| Restoring an etcd snapshot taken before 2026-12-08 | Brings the binding back with the rest of the data |
| `kubeadm join --control-plane` (playbook 07), or a restore | Writes that node's `/etc/kubernetes/admin.conf` in the default group |

Remove the binding again:

```bash
kubectl get clusterrolebinding kubeadm:cluster-admins && kubectl delete clusterrolebinding kubeadm:cluster-admins
kubectl auth can-i '*' '*' --as=kubernetes-admin --as-group=kubeadm:cluster-admins   # must be: no
```

After a join or a restore, also give that node an `admin.conf` in the
platform group. Nothing secret is printed, and the old file stays in place
unless the new one works:

```bash
ansible <node> -b -m shell -a '
  set -e; umask 077
  kubectl --kubeconfig /etc/kubernetes/admin.conf -n kube-system get cm kubeadm-config \
    -o jsonpath="{.data.ClusterConfiguration}" > /root/cc.yaml
  kubeadm kubeconfig user --config /root/cc.yaml \
    --client-name "kif-admin-$(hostname)" --org kif:platform-admins --validity-period 8760h > /root/admin.conf.new
  rm -f /root/cc.yaml
  KUBECONFIG=/root/admin.conf.new kubectl auth can-i "*" "*"
  install -m 600 /root/admin.conf.new /etc/kubernetes/admin.conf && rm -f /root/admin.conf.new'
```

Do this on `tf-ha-control1` before running playbook 05, which copies that
node's `admin.conf` to the host as `~/.kube/kubernetes-in-finance.conf`.

`kubeadm certs renew` keeps a certificate's subject, so renewed `admin.conf`
files should stay in `kif:platform-admins`. Verify this the first time: run
`sudo kubeadm certs check-expiration`, then
`kubectl --kubeconfig /etc/kubernetes/admin.conf auth whoami` on that node.
The current admin certificates expire on **2027-12-08**, and kubeadm's own
certificates on **2027-11-29**. Prometheus raises a ticket 30 days before any
of them expires and pages at 7 days
([certificate renewal](docs/runbooks/certificate-renewal.md)).

## Disaster recovery

The full-platform DR is scripted in `scripts/dr/`. Every phase is a dry run
unless given `--execute`; the destroy step also needs a GO preflight and a
typed confirmation. Each run keeps its evidence (state before and after,
every command with its time, test logs) in one directory. See the
[run sheet](docs/dr/DR-PLAN-full-platform.md#5a-automation-scriptsdr) and the
[2026-11-29 results](docs/dr/DR-PLAN-full-platform.md#9-results-2026-11-29).

## Continuous integration

Every push and pull request to `main` or `development` is validated on
GitHub-hosted runners: yamllint, ansible-lint (`production` profile),
syntax checks of every playbook, `terraform fmt` and `validate`,
ShellCheck, pytest, Prometheus rule and Alertmanager routing tests, image
signature and vulnerability checks, the reference ledger image, a secret
scan, and a check that platform changes carry a change record. Seven of
these are required to merge to `main`. CI never connects to the cluster:
Kubernetes objects are pulled from `main` by Flux
([ADR-011](docs/decisions/ADR-011-gitops-flux.md)), and everything else
stays a reviewed manual step (see
[ADR-005](docs/decisions/ADR-005-github-actions-orchestration.md)).

Run the same checks locally:

```bash
pip install "ansible-core==2.21.6" "ansible-lint==26.11.0" "yamllint==1.38.0" pytest
ansible-galaxy collection install -r ansible/requirements.yml
yamllint .
(cd ansible && ANSIBLE_CONFIG=ansible.cfg ansible-lint -c ../.ansible-lint playbooks/ roles/)
terraform -chdir=terraform fmt -check -recursive
python3 -m pytest tests
```

## Engineering Principles

- Document architectural decisions, alternatives and trade-offs.
- Automate infrastructure and configuration wherever practical.
- Design for failure, recovery and operational verification.
- Apply least privilege and explicit security boundaries.
- Treat observability as an operational requirement.
- Define measurable acceptance criteria and retain validation evidence.
- Preserve traceability between proposed changes, authorization,
  implementation and validation.
- Keep human accountability central to AI-assisted engineering.

### Human Judgment in AI-Assisted Engineering

AI can accelerate technical investigation, generate diagnostic
commands, and interpret system behaviour. However, technical
fluency does not guarantee situational awareness or sound
engineering judgment.

Effective engineering requires human oversight to:
- Maintain awareness of the overall architecture and project lifecycle.
- Challenge assumptions and recognize when an investigation is premature.
- Distinguish symptoms from root causes.
- Prioritize work according to dependencies and project objectives.
- Validate AI-generated recommendations against actual system state.

**Example from this project:** During load-balancer configuration,
AI pursued increasingly detailed HAProxy diagnostics before
recognizing that Kubernetes had not yet been initialized.
Human intervention identified the sequencing problem and
redirected the investigation.

**Engineering principle:** AI should augment engineering
judgment, not replace it.

**AI proposes. Evidence challenges. Humans authorize. Automation executes.
Validation confirms.**
