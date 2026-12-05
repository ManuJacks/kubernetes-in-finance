# ADR-008: Default-deny network policy with Cilium

- **Status:** Accepted 2026-11-29. Applied by
  [CHG-2026-11-29-network-default-deny](../changes/CHG-2026-11-29-network-default-deny.md);
  the drill reports CONTAINED
- **Scope:** every namespace except `kube-system` (phase 2, deferred until
  the error budget is at least Low: [policy](../observability/error-budget-policy.md#decisions-made-under-this-policy))
- **Applied by Flux** since 2026-11-30 (ADR-011), and new namespaces since
  then (`flux-system`, `cosign-system`) carry their own policies
- **Date:** 2026-11-29

## Context

The cluster had no NetworkPolicy and no CiliumNetworkPolicy, so every pod
could reach everything. On 2026-11-29 a compromised-workload drill
(`scripts/drills/compromised-workload.sh`) ran an attacker pod in
`app-team-a` with the tenant's own security posture (Pod Security
`restricted`, no service-account token). It reached all 7 paths that should
be closed:

| Path | Reached |
|---|---|
| Another tenant's service (`web.app-team-b`) | Yes |
| The Kubernetes API | Yes |
| Vault on the host (`10.97.3.1:8200`) | Yes |
| Platform metrics (kube-state-metrics) | Yes |
| Hubble relay | Yes |
| A control-plane kubelet (`:10250`) | Yes |
| The internet | Yes |

Identity controls held: the tenant's service account cannot read Secrets in
other namespaces. The network was the open layer. That matters for an
attacker who finds a token elsewhere, and for any service that trusts its
network rather than authenticating callers.

## Decision

### Zones

| Zone | Namespaces | Policy |
|---|---|---|
| Workloads | `app-team-*` | Reach their own namespace only |
| Security | `debug-system` | One named destination per workload; nothing in, except the API server to the incident MCP pod's metrics port ([CHG-2026-12-05](../changes/CHG-2026-12-05-production-debug-slo.md)) |
| Platform | `kube-system` | Not yet: phase 2 |
| Everything else | `default`, `kif-jenkins-throwaway` and any new namespace | Default deny |

### Mechanism

1. **One cluster-wide baseline** (`kubernetes/network-policy/baseline.yaml`,
   a CiliumClusterwideNetworkPolicy) selects every pod outside `kube-system`.
   It sets `enableDefaultDeny` for ingress and egress and allows only DNS to
   CoreDNS. A new namespace is closed until someone writes its allows.
2. **Allows live with the thing they serve:**
   - Each tenant's `tenant-same-namespace` policy is in its own manifest
     (`kubernetes/tenants/`), so onboarding a tenant delivers its policy
     with it.
   - `debug-system`'s policies (`kubernetes/network-policy/debug-system.yaml`)
     allow the grant reaper and the production-debug pods to reach the API
     (`toEntities: kube-apiserver`, port 6443), and the Vault smoke test to
     reach Vault (`toCIDR` the one host address, port 8200).
   - The one ingress allow in `debug-system`: the API server to the
     production-debug incident MCP pod on port 9464, its metrics port, for
     the host Prometheus's scrape through the pod proxy. That traffic
     arrives from the control planes' Cilium router addresses, which Cilium
     identifies as `remote-node`, so the rule allows `kube-apiserver` and
     `remote-node`, to that port only. It is the single exception to the
     broad-entity guardrail; selecting control-plane nodes alone would need
     Cilium's node-selector labels (an agent restart on every node)
     (CHG-2026-12-05-production-debug-slo).
3. **Drops are silent** (`policy-deny-response: none`, unchanged), and they
   are diagnosed with Hubble policy verdicts, not with error responses.

### Why Cilium policies, not Kubernetes NetworkPolicy

Cilium enforces both, but plain NetworkPolicy lacks two things this design
needs. First, there is no cluster-wide policy, so a default deny would have
to be copied into every namespace and a new namespace would start open.
Second, there is no `kube-apiserver` entity: allowing "the API" would mean
listing control-plane IPs, which changed in the 2026-11-29 DR.

### Validation before adoption

On 2026-11-29, each construct was checked in a throwaway namespace before
being written for real:

- `enableDefaultDeny` with no ingress rules blocks traffic in and out,
  including within the namespace.
- DNS-only egress still resolves names.
- Kubelet readiness probes keep working under default deny.
- `toEntities: kube-apiserver` reaches the API through its Service.
- `toCIDR` with a `/32` reaches Vault and nothing else.

## Consequences

- **Onboarding must ship allows.** A namespace with workloads and no
  allows has DNS and nothing else. This is the intended secure default,
  and the golden-path onboarding work will generate the policy.
- **Label-based trust in `debug-system`.** A pod that carries
  `app.kubernetes.io/name: production-debug-grant-reaper` gets API egress.
  Only identities that can already create pods in `debug-system` can set
  that label, and that is already privileged (RBAC, and production-debug's
  admission policy).
- **Not covered here:** `kube-system`, host traffic (the Cilium host
  firewall stays off), and L7 rules such as DNS name allowlists or HTTP
  paths. Each is a separate decision.
- **The Jenkins smoke-test namespace** gets DNS only; a future smoke test
  needs its own allow.
- **Guardrails:** `tests/test_network_policy.py` rejects broad entities
  (`world`, `all`, `cluster`, `host`, `remote-node`), CIDRs wider than one
  host, and entity or CIDR allows without a port. It checks that every
  tenant reaches only its own namespace.

## Verification

`scripts/drills/compromised-workload.sh` must report **CONTAINED**: the
attacker pod reaches its own namespace and DNS, and nothing else, with the
drops shown by Hubble. The grant reaper, the Vault smoke test and
production-debug's live tests must still pass.
