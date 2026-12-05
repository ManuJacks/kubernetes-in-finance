# CHG-2026-12-04: containerd reads per-registry trust from certs.d

Written with the production-debug Change template
(`docs/procedures/CHANGE_REQUEST_TEMPLATE.md` in
[production-debug](https://github.com/ManuJacks/production-debug)).

| Field | Value |
|---|---|
| Type | Standard (lab) |
| Related records | production-debug runbook "Jenkins Sev 2: private registry trust failure", Phases A, B and E; worker registry-trust inspector |
| Configuration items | `/etc/containerd/config.toml` on `tf-ha-worker1..2` (and every node the role manages); `/etc/containerd/certs.d/10.97.0.1:5443/` on the workers |
| Implemented by | Ansible role `containerd` (`templates/config.toml.j2`) |
| Risk | Low: containerd restarts once per node; running containers are not restarted. A malformed `config.toml` stops containerd on that node, detected at once by `systemctl is-active containerd` |
| Error budget at approval | **Exhausted**, −103.4 min, 97.1 counted hours (2026-12-04 19:12Z). Allowed under freeze exception 3: worker containerd configuration is off the API path, and backout is one step (restore `config.toml`, restart containerd). Recorded retroactively on 2026-12-05; the record did not state the budget when written |
| Status | **Applied by hand to `tf-ha-worker1` and `tf-ha-worker2` on 2026-12-04** during production-debug lab testing; this change makes the role agree |

## Justification

containerd 2.3.7 on the workers ran with
`[plugins."io.containerd.cri.v1.images".registry] config_path = ''`, so it
ignored `/etc/containerd/certs.d` entirely. Trust in the lab registry
`10.97.0.1:5443` came only from the OS trust store
(`/usr/local/share/ca-certificates/kif-throwaway-registry-ca.crt`, added by
hand on 2026-11-30). As a result:

- the per-registry `hosts.toml` and `ca.crt` that the registry-trust runbook
  inspects, removes and restores had no effect on image pulls;
- the worker inspector reported on files containerd did not read, so its
  evidence did not reflect the runtime's real trust;
- restoring `certs.d` (the runbook's fix) would not have recovered pulls.

## Implementation

1. Template: add `config_path = "/etc/containerd/certs.d"` under
   `[plugins."io.containerd.cri.v1.images".registry]`.
2. On each worker (applied by hand, one at a time): back up
   `config.toml` to `config.toml.pre-certsd`, append the same table, write
   the known-good `hosts.toml` for `10.97.0.1:5443` and its recovery copy
   `hosts.toml.pre-fault`, restart containerd.
3. Verify: `containerd config dump` shows the path; `systemctl is-active
   containerd`; `crictl pull 10.97.0.1:5443/platform/jenkins-agent:1.0`
   succeeds; all nodes `Ready`.

## Backout plan

Per node: restore `config.toml.pre-certsd` and restart containerd. Trust then
falls back to the OS trust store.

## Trade-offs accepted

- Nodes trust a registry CA from either the OS store or `certs.d`. The
  registry-trust exercise removes both (runbook B2).
