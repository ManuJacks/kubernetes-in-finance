# Governance Model

## 1. Purpose

Establish a practical change-governance model for infrastructure and
Kubernetes platform operations in a financial-services context.

The model uses ServiceNow as a reference ITSM system while keeping the
underlying process independent of any specific vendor.

## 2. Governing principle

No significant change should reach a governed environment without an
identifiable owner, documented justification, assessed risk, appropriate
authorization, a controlled implementation and verified evidence.

## 3. Change lifecycle

### 3.1 Request
Capture:
- Change identifier.
- Requester and owner.
- Business and technical justification.
- Affected services and configuration items.
- Proposed implementation window.

### 3.2 Assess
Evaluate:
- Technical impact and dependencies.
- Security and operational risks.
- Customer and service impact.
- Capacity implications.
- Implementation complexity.
- Backout and recovery feasibility.

**Platform-wide risk: the hypervisor and host networking.** Every VM, both
load balancers and the whole cluster run under one multipassd on one host.
A change to it is rated **High, platform-wide**, whatever its size: on
2026-11-22 a memory resize crashed multipassd and took the API down
([PRB-2026-11-22-hypervisor-single-point-of-failure](docs/problems/PRB-2026-11-22-hypervisor-single-point-of-failure.md),
action 6). Such a change record states:

- Risk **High**, platform-wide.
- A fresh etcd snapshot taken immediately before, and where it is.
- The platform owner watching while it runs.

The paths it covers: `terraform/` (the VMs), the multipass and host
network scripts (`scripts/multipass-node.sh`,
`scripts/multipass-load-balancer.sh`, `scripts/recover-multipassd.sh`,
`scripts/host-frontend-bridge.sh`, `scripts/readdress.py`),
`ansible/roles/host-networking/` and `ansible/playbooks/09-host-networking.yml`. The `change-record` CI check
fails a pull request that touches them unless its change record says
`| Risk | **High` and names the etcd snapshot.

### 3.3 Authorize
Obtain the approvals appropriate to the change classification and risk.

Approval must occur before implementation, except for the explicitly
controlled emergency process.

### 3.4 Prepare
Document:
- Implementation steps.
- Tested artifacts and source revision.
- Validation steps.
- Backout plan.
- Communications and escalation requirements.
- Monitoring requirements.

### 3.5 Implement
Execute the authorized change within its approved scope and window.

Record the actual implementation, deviations and relevant identifiers.

### 3.6 Verify
Confirm:
- Expected technical outcome.
- Service health and availability.
- Security and policy checks.
- Relevant alerts and monitoring signals.
- No unacceptable unintended impact.

### 3.7 Close
Retain implementation and validation evidence.

Record the actual outcome, deviations, failures and any required follow-up.

## 4. Change classification

### Standard change
A repeatable, documented and formally pre-authorized procedure with
established risk controls.

A change is not standard merely because it appears small.

### Normal change
A change requiring assessment and approval before scheduled implementation.

Examples include Kubernetes version upgrades, network architecture changes
and significant platform configuration changes.

### Emergency change
A time-critical change required to address a serious incident, vulnerability
or imminent operational risk.

Emergency changes still require appropriate authorization, safeguards,
evidence and retrospective review.

## 5. Separation of duties

The governance model recognizes these responsibilities:

| Role | Responsibility |
|---|---|
| Requester | Initiates and justifies the change |
| Engineer | Prepares the technical implementation |
| Reviewer | Reviews the proposed implementation |
| Change authority | Authorizes the change |
| Implementer | Executes the authorized change |
| Validator | Confirms the result |
| Auditor | Examines retained evidence |

A small lab may simulate multiple roles. The design must not confuse this
simulation with genuine organizational segregation of duties.

## 6. System responsibilities

| System | Responsibility |
|---|---|
| ServiceNow or equivalent | Request, approvals, schedule and closure |
| GitHub | Source control, peer review and implementation history |
| Terraform | Infrastructure provisioning |
| Ansible | Operating-system configuration |
| Flux CD | Kubernetes desired-state reconciliation |
| Monitoring platform | Health and operational evidence |

These responsibilities are deliberately separated.

GitOps reconciliation is not itself a change approval mechanism.

## 7. Change evidence

Each governed change should link to:

- Change identifier.
- Approved scope and risk assessment.
- Approval records.
- Source commit and pull request.
- Artifact or deployment identifier.
- Implementation record.
- Validation results.
- Relevant monitoring evidence.
- Backout execution, if required.
- Closure and post-implementation review.

The change record (`docs/changes/CHG-*.md`) goes in the same pull request as
the change. The CI check `change-record` (`scripts/ci/check_change_record.py`)
fails a pull request that touches `ansible/`, `terraform/`, `monitoring/`,
`kubernetes/`, `vault/` or `scripts/dr/` without one. The only exception is
a commit trailer `No-Change-Record: <reason>`, for edits that change nothing
that runs. Added 2026-12-05: five of the first fifteen change records were
written after their change.

The check cannot see a change applied to the live platform before its pull
request exists. Only the record's implementation timestamps show that.

## 8. Operational controls

The reference model will address:

- Change freezes.
- Conflicting change windows.
- Failed-change tracking.
- Emergency-change review.
- Unauthorized drift.
- Rollback and recovery.
- Evidence retention.
- Access reviews.

## 9. AI and change governance

AI-generated code, configuration and documentation must be identifiable
and reviewable.

AI may prepare change proposals and evidence packages.

AI cannot approve its own work or independently authorize a governed
production change.

Human approval remains mandatory for execution outside explicitly
authorized, bounded automation.

## 10. Implementation approach

The project will initially demonstrate this lifecycle using repository
artifacts and simulated change records.

A real ServiceNow integration may be added later through an approved API
integration.

The reference model is not a substitute for an institution's own policies,
risk appetite, regulatory obligations or approval authority.
