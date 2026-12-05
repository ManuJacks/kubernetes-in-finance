# CHG-2026-12-04: record exec sessions and the incident operator in the API audit log

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Normal |
| Related records | [CHG-2026-11-27](CHG-2026-11-27-apiserver-audit.md); production-debug ADR 010 (incident sessions), whose bundle includes these audit events |
| Configuration items | `/etc/kubernetes/audit/policy.yaml` on `tf-ha-control1..3` |
| Implemented by | Ansible `15-apiserver-audit.yml`, role `apiserver-audit` (unchanged); the policy checksum annotation makes each API server restart once |
| Risk | Moderate, as CHG-2026-11-27: each API server restarts once, one node at a time, stop on first failure. Volume grows by the operator identity's requests during incident sessions and by exec sessions |
| Error budget at approval | **Exhausted**, −103.1 min, 97.6 counted hours (2026-12-04 19:42Z). **Error budget exception** (platform owner override): this change restarts all three API servers, which is on the API path, so no freeze exception covers it. The platform owner approved it in session on 2026-12-04 (Status row). Reason: operator `exec` into incident-session pods was not audited, a gap in the record of privileged access. Recorded retroactively on 2026-12-05; the record did not state the budget when written. **Classification reviewed 2026-12-05** by the AI assistant (Claude), on the platform owner's delegation; the owner remains accountable for the risk accepted ([AI engineering governance](../ai-engineering/AI_ENGINEERING_GOVERNANCE.md), Accountability). Confirmed as an override, not exception 2: the change does fix a security gap (unaudited privileged `exec`), but the policy lists any change on the API path as not allowed, and restarting the API servers is one. Measured cost: one failed API probe in the 19:40–19:50Z window (19:43:33Z, 1 of 60 samples), from the restarts one node at a time behind the load balancer |
| Status | **Implemented 2026-12-04 19:42–19:45 UTC** (approved by the operator in session) |

## Justification

Found on 2026-12-04 while testing production-debug incident sessions on the lab:

1. **Exec sessions were not recorded.** kubectl 1.30 and later opens `exec`,
   `attach` and `port-forward` over WebSockets: the request is a `GET` on
   `pods/exec`. The policy recorded `pods/exec` only through its "any other
   write" rule, which matches `create`, the verb of the older SPDY transport.
   In one session, about ten exec sessions into the operator console, the MCP
   pod and node-shell pods left 2 audit events, both from SPDY fallbacks
   during a containerd restart.
2. **The incident operator's reads were not recorded.** The production-debug
   operator identity holds cluster-admin for an incident session. Its writes
   were recorded; what it read was not.

## Implementation

1. Two rules, after the diagnostic-identity rule and before "any other
   write": `Metadata` for every request by
   `system:serviceaccount:debug-operator:prod-debug-operator`, and `Metadata`
   for `pods/exec`, `pods/attach` and `pods/portforward` with any verb.
   Earlier rules still win: Secrets and tokens stay metadata-only, and access
   changes stay `RequestResponse`.
2. Preconditions and run as CHG-2026-11-27 (runbook `apiserver-audit.md`).
3. Verify: `kubectl exec` into any pod, then find a `get` on `pods/exec`
   from your user in `/var/log/kubernetes/audit/audit.log` on the node that
   served it.

## Test plan and evidence (before applying)

- `scripts/validate-apiserver-audit-policy.sh`: valid for kube-apiserver
  v1.36.6.
- `tests/test_apiserver_audit.py`: a first-match evaluator of the policy
  shows exec, attach and port-forward recorded for `get` and `create`; the
  operator identity's reads recorded, its RBAC changes still in full, its
  Secret reads metadata-only; nodes' and the scheduler's routine reads not
  recorded.

## Backout plan

Revert the policy and re-run the playbook, as CHG-2026-11-27.

## Post-implementation review

| Question | Answer |
|---|---|
| Preconditions met? | Yes. All three `/readyz` 200; etcd backup 37 minutes old (`etcd-backup.service` success, 19:04 UTC); policy valid for v1.36.6; check-mode run clean |
| Implemented as planned? | Yes. Three nodes in turn, `failed=0`, two changes each (policy, manifest annotation) |
| Success check met? | Yes. A WebSocket `kubectl exec` at 19:45:14 UTC was recorded as `get` on `pods/exec` (user, namespace, pod, 101) |
| Unplanned impact? | `tf-ha-control3` reported NotReady for about 30 s while its own API server restarted (its kubelet talks to the local API server); Ready again at 19:45:27. Same behaviour as CHG-2026-11-27 |

