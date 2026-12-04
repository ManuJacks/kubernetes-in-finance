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
| Status | **Proposed; not applied.** Policy validated against kube-apiserver v1.36.6 |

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
