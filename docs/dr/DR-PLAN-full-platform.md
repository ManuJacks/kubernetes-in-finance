# DR plan: full platform rebuild from backups

| Field | Value |
|---|---|
| Status | **Executed 2026-11-29: RECOVERED** in about an hour (API 50 min, Vault 60 min; [section 9](#9-results-2026-11-29)). [Section 8](#8-tabletop-findings-2026-11-27) lists 24 findings: 18 from the tabletop (2026-11-27) and automation (2026-11-28), and 6 found during the live run (T19–T24). Now 17 closed, 1 answered (T9), 5 noted and accepted, **1 open: T12**, a second off-site copy of the USB backup |
| Owner | Operator (robert); executed with Claude |
| Related | [etcd backup and restore](../runbooks/etcd-backup-restore.md), [Vault restore drill](../runbooks/vault-restore-drill.md), [ADR-007](../decisions/ADR-007-external-vault-secrets-management.md), [API audit runbook](../runbooks/apiserver-audit.md) |

## 1. Scenario

Every platform VM is lost: three control planes, two workers, and the two
load balancers (`tf-ha-*`, `api-lb1-new`, `api-lb2-new`). The Vault service is lost too: its
data directory `/opt/vault/data` and its configuration.

What survives, because it is what a real event of this kind leaves:

- the host OS, Multipass, Docker, and this repository;
- the host NFS export `/srv/k8s-etcd-backups` (hourly etcd snapshots and,
  once gap T1 is closed, encrypted cluster PKI);
- the encrypted Vault backup on removable media (USB);
- KeePassXC (`KIF Infrastructure/Vault`): unseal shares, passphrases;
- the host monitoring stack (Prometheus, Alertmanager, Grafana, ntfy).

Out of scope: losing the host itself (that needs an OS rebuild and is the
single failure domain recorded in ADR-007 and PRB-2026-11-22-hypervisor),
the throwaway Jenkins and registry containers.

## 2. Objectives

| Objective | Target | Basis |
|---|---|---|
| RTO: Kubernetes API available through the VIP | 2 h from "go" | One operator, scripted rebuild |
| RTO: workloads Ready, admission guard and grant reaper active | 2 h 30 min | |
| RTO: Vault unsealed, Kubernetes logins work | 3 h | Needs the operator in person |
| RPO: cluster state | 1 h | Hourly etcd snapshots |
| RPO: Vault | Last Vault backup; must be newer than the last Vault change | Gap T4. Since 2026-12-07 automatic backups every 6 hours bound it to 6 h ([CHG-2026-12-06](../changes/CHG-2026-12-06-vault-automatic-backups.md)); after a Vault change, still take one by hand |

Measured, not estimated: every phase in section 5 records start and end
times in the timing sheet (section 7).

## 3. Roles

| Role | Who | Needed for |
|---|---|---|
| Operator | robert | Go/no-go, USB disk, gpg passphrase, 3 of 5 unseal shares, Vault login, host sudo |
| Executor | Claude | Terraform and Ansible runs, verification, evidence capture, timing |

The operator must be present for phases 0, 4 and the final go/no-go.

## 4. Preconditions (go/no-go)

All must be true. Any "no" stops the exercise before phase 1.

1. Every tabletop gap marked blocking in section 8 is closed.
2. A fresh etcd snapshot from all three members, less than 1 hour old, on
   the NFS export, verified with `etcdutl snapshot status`.
3. The encrypted PKI backup from the same hour exists and has been
   test-decrypted (gap T1).
4. A fresh encrypted Vault backup on the USB disk, taken after the last
   Vault change, with its SHA-256 recorded (gap T4).
5. The KIF CA key and Vault TLS key backups exist and have been located
   (gap T6).
6. The 24-hour Vault login check is done (the DR must not reset it first).
7. Host clock synchronised (`11-time-sync.yml`); host has at least 6 GiB
   free with the old VMs gone (they release their memory first).
8. The operator has blocked out 3 hours and has every credential to hand.

**Point of no return: phase 1.** After the VMs are deleted the only way
back is forward through this plan.

## 5. Procedure

### Phase 0: capture the "before" state (operator present)

- Record `kubectl get nodes,ns`, every production-debug RoleBinding, the
  admission policy generation, `vault status`, Vault auth config readback,
  monitoring targets. This is what "recovered" is compared against.
- Run the backups in preconditions 2–4 and record checksums.

### Phase 1: destroy (point of no return)

```bash
cd terraform && terraform destroy          # five Kubernetes VMs
multipass delete --purge api-lb1-new api-lb2-new   # not in the Terraform lifecycle (T7)
sudo systemctl stop vault && sudo mv /opt/vault/data /opt/vault/data.dr-$(date +%s)
```

Vault's old data is moved aside, not deleted, until phase 6 passes.

### Phase 2: rebuild the VMs and re-address

```bash
terraform apply                             # five Kubernetes VMs
scripts/multipass-load-balancer.sh create api-lb1-new zone2 ...   # arguments from main.tf
scripts/multipass-load-balancer.sh create api-lb2-new zone3 ...
```

New VMs get new DHCP addresses (gap T2). Re-address the repository from
the new VMs before anything else runs against them:

```bash
scripts/readdress.py            # dry run: the old -> new map and a diff
scripts/readdress.py --apply    # rewrite inventory, HAProxy backends, kubeadm template, Prometheus, docs
```

It refuses a map with a missing VM, a duplicate address or a change of zone
subnet. The NFS export and host NAT rules are per subnet and need no change.

### Phase 3: Kubernetes from the restored state

1. `01-common.yml`, `02-load-balancers.yml`, `09-host-networking.yml`,
   `11-time-sync.yml`.
2. Restore the cluster PKI to `tf-ha-control1:/etc/kubernetes/pki` from the
   encrypted backup (gap T1).
3. Restore etcd on `tf-ha-control1` only, as a new single-member cluster
   from the newest snapshot (gap T3 procedure):
   `etcdutl snapshot restore <snap> --data-dir /var/lib/etcd
   --name tf-ha-control1 --initial-cluster tf-ha-control1=https://<ip>:2380
   --initial-advertise-peer-urls https://<ip>:2380`.
4. `kubeadm init` on control1 with the restored PKI and data directory
   (`--ignore-preflight-errors=DirAvailable--var-lib-etcd`). kubeadm reuses
   the CA and service-account keys, so every existing token, kubeconfig and
   the Vault reviewer JWT stay valid.
5. Join control2 and control3 (`04`, `07`), then the workers (`08`). They
   join as new etcd members; nothing is restored on them.
6. Do **not** re-run add-on playbooks (`06-cilium`, `06b`, `06c`) blindly:
   their objects are already in etcd. Run them only if their pods do not
   come back (tabletop open question, T9).
7. `15-apiserver-audit.yml` (kubeadm drops the audit flags, runbook
   "Known limit"); `10-etcd-backup.yml`.
8. **Added 2026-11-30, not yet rehearsed:** Flux and the image-verification
   webhook come back with etcd (ADR-011, ADR-012). Order matters:
   - Until `cosign-system/policy-controller-webhook` is Ready, **no pod can
     be created in a tenant namespace** (`failurePolicy: Fail`). Check it
     before expecting tenant `web` pods. Its certificate Secret is restored
     with etcd.
   - Flux re-applies `main` within 5 minutes once source-controller reaches
     github.com. If the restored etcd is older than `main`, Flux moves the
     cluster forward to `main`. That is the intended state, but the Phase 0
     comparison will show the difference.
   - Before Phase 0, declare the DR as a planned maintenance window
     ([error budget policy](../observability/error-budget-policy.md#planned-maintenance)),
     merged before the destroy. The 2026-11-29 run wasn't declared, and it
     spent the month's budget on its own.

### Phase 4: Vault (operator present)

1. Rebuild the Vault host configuration from the repository (gap T5:
   `vault-server` role), install the TLS key and certificate from backup
   (gap T6).
2. Start Vault, restore the Raft snapshot from the USB backup
   (`vault operator raft snapshot restore -force`), unseal with 3 shares.
3. No Kubernetes auth reconfiguration should be needed: the CA, the
   service-account signing key and the reviewer Secret are all restored.
   If logins fail, re-run CHG-2026-11-26 step 3.

### Phase 5: verify

Every check is an existing, scripted test. "Recovered" means all pass.

| Check | Command | Pass |
|---|---|---|
| API through the VIP | blackbox `api-vip` probe, `kubectl get --raw /readyz` | 200 |
| Nodes | `kubectl get nodes` | 5/5 Ready |
| State restored | Phase 0 comparison | Same namespaces, tenants, policy generation, no lost objects newer than RPO |
| Admission guard | `scripts/test-access-guard.sh kubernetes-admin@kubernetes` | 27/27 |
| Grant reaper | `scripts/test-grant-reaper.sh kubernetes-admin@kubernetes` | all pass |
| API audit | runbook "Verify" | grant, revoke and SA reads recorded |
| Vault | `vault status`, `scripts/vault-kubernetes-smoke-test.sh` | unsealed; 200 / 403 |
| GitOps | `flux get kustomizations` | all Ready at the `main` commit |
| Tenants | `scripts/drills/tenant-onboarding.sh` for each tenant | ONBOARDED |
| Monitoring | every target up, no unexpected alert | `VaultSealed` and burn-rate alerts resolved |

### Phase 6: close out

Remove `/opt/vault/data.dr-*`, write the game-day record and the
post-incident review with the timing sheet, and update this plan with
what was wrong.

## 5a. Automation (scripts/dr)

Each phase is a script. **Every state-changing script is a dry run unless
given `--execute`**, and prints exactly what it would run. A test puts fake
`terraform`, `multipass`, `sudo`, `ansible-playbook`, `kubectl`, `vault` and
`gpg` first on `PATH` and fails if a dry run calls any of them.

| Script | Phase | Changes state | Needs the operator for |
|---|---|---|---|
| `00-preflight.sh` | Go/no-go (section 4) | No; starts the run directory | Confirming the MANUAL items |
| `10-capture-before.sh` | 0 | No | |
| `20-destroy.sh --execute` | 1, point of no return | Yes; refuses unless the run's preflight was GO, then asks for a typed phrase | Sudo (Vault) |
| `30-rebuild.sh --execute` | 2 | Yes | |
| `40-restore-cluster.sh --execute` | 3 | Yes | gpg passphrase (cluster PKI), sudo (read the export) |
| `50-restore-vault.sh --execute` | 4 | Yes | sudo, gpg passphrases, 3 of 5 unseal shares |
| `60-verify.sh` | 5 | No (the tests clean up after themselves) | |

Evidence for one exercise goes to
`~/.local/share/kubernetes-in-finance/dr-runs/<run>/`: `preflight.md`,
`before.json`, `after.json`, `verify.md`, `timing.md`, `commands.log` and one
log per test. `capture-state.py` and `compare-state.py` make "recovered"
mean "the same as before": same CA and service-account key, same nodes, every
object by name, the same access model, Vault unsealed, every monitoring target
up.

**Rehearsal 2026-11-28 04:59 UTC** (run `20261128T045918Z`): preflight
NO-GO for the right reasons (T4 open, 24-hour check pending, control2/3 PKI
archives not yet written); before-state captured (310 objects, 18 kinds);
phases 1–4 printed in full as dry runs; phase 5 run for real against the
healthy cluster: **RECOVERED, every check passed** (identities, nodes, all
objects identical, access model, Vault, 15/15 targets, admission guard 27/27,
grant reaper, Vault login 200/403, API via VIP). A verification that passes
on a healthy cluster and fails on each injected regression (tests) is what
makes its result after the DR meaningful.

### Run sheet

```bash
cd ~/Code/kubernetes-in-finance
scripts/dr/00-preflight.sh                 # must print GO
scripts/dr/10-capture-before.sh
scripts/dr/20-destroy.sh                   # read the dry run first
scripts/dr/20-destroy.sh --execute         # point of no return
scripts/dr/30-rebuild.sh --execute
scripts/dr/40-restore-cluster.sh --execute # gpg passphrase
scripts/dr/50-restore-vault.sh --execute   # sudo, passphrases, unseal shares
scripts/dr/60-verify.sh                    # RECOVERED or not
```

## 6. Abort and failure handling

Before phase 1: abort freely. After phase 1 there is no rollback; a failed
step is fixed forward. If the RTO is exceeded by 50 %, stop, record where,
and decide whether to continue tonight or resume later (the cluster is a
lab; the clock is the evidence).

## 7. Timing sheet

| Phase | Start (UTC) | End (UTC) | Duration | Notes |
|---|---|---|---|---|
Filled in from the 2026-11-29 run (`timing.md` in the run directory). A
phase that was re-run after a failure is timed from its first start to its
last end, so fixing the procedure mid-run counts against the RTO.

| Phase | Start (UTC) | End (UTC) | Duration | Notes |
|---|---|---|---|---|
| 0 Before state and backups | 19:40:09 | 19:40:12 | 3 s | Preflight GO at 19:40:00 |
| 1 Destroy | 19:50:55 | 19:55:22 | 4 min 27 s | "Go" = 19:50:55 |
| 2 Rebuild VMs | 19:55:47 | 20:12:33 | 16 min 46 s | 6 attempts: T19–T23 fixed mid-run |
| 3 Kubernetes restored | 20:14:06 | 20:48:19 | 34 min 13 s | 2 attempts (T24). API ready by 20:41:01 = RTO 1 |
| 4 Vault | 20:49:30 | 20:51:14 | 1 min 44 s | Unsealed and active 20:51:14 |
| 5 Verify | 20:51:32 | 20:52:43 | 1 min 11 s | RECOVERED |

## 8. Tabletop findings, 2026-11-27

Walked the procedure against the repository and the live lab, without
changing anything.

| # | Finding | Blocking | Fix | Status |
|---|---|---|---|---|
| T1 | **Cluster PKI was not backed up.** `/etc/kubernetes/pki` (CA, service-account signing key, front-proxy and etcd CAs) exists only on the control-plane VMs. Losing them makes the etcd snapshots restore into a cluster with a new identity: every ServiceAccount token, kubeconfig and the Vault reviewer JWT become invalid | Yes | Encrypted PKI archive written next to every etcd snapshot, to a public key whose private half is held offline | `etcd-backup` role encrypts the CA-level keys with `gpg --recipient-file` beside each snapshot, to the KIF DR backup key | **Closed 2026-11-28.** Live on all three control planes; first archive `cluster-pki-tf-ha-control1-20261128_043515Z.tar.gpg` encrypted to key `3A4B349DEC36404A`, no plaintext, backup status 1. Operator test-decrypt the same day: all 8 files (`ca`, `sa`, `front-proxy-ca`, `etcd/ca`), dated 2026-11-04 (cluster creation), `ca.crt` the same size as the CA Vault trusts |
| T2 | **VM addresses are not stable.** Multipass assigns DHCP addresses; rebuilt VMs get new ones. Addresses are hard-coded in `ansible/inventory/hosts.yml`, `group_vars/load_balancers.yml` (HAProxy backends), `kubeadm-init.yaml.j2` (`advertiseAddress`), `monitoring/prometheus/prometheus.yml`, and become etcd peer URLs and certificate SANs | Yes | Re-address, not pinning (operator decision 2026-11-28): `scripts/readdress.py` maps each node's old address (inventory) to its new one (`multipass list`) and rewrites whole addresses only, in two phases so swaps are safe. History is never rewritten | **Closed 2026-11-28.** 10 tests; simulated rebuild on a copy of the repository: 7 VMs remapped, 8 files rewritten, no old address left, history byte-identical, VIP untouched |
| T3 | **The etcd runbook restores one member in place.** Section 6 stops and restores the local member only. For a three-member cluster on new VMs the snapshot must seed a new single-member cluster, and the other two must join fresh. Never rehearsed | Yes | `17-restore-control-plane.yml` and the etcd runbook's section 7 "Full rebuild": refuses a node with a cluster, checks the restored CA against the before-state **before** touching etcd, restores a single-member cluster, `kubeadm init` on top, removes stale Nodes | **Closed 2026-11-29:** proven by the DR (section 9): `kubeadm init` on the restored etcd data and PKI, then 4 joins |
| T4 | **The Vault backup is older than the last Vault change.** USB backup `kif-vault-20261127T054931Z`; `auth/kubernetes/config` was rewritten 2026-11-28T00:15Z. Restoring it brings back the expiring reviewer JWT and every login fails | Yes | New encrypted backup before DR; policy: back up after every Vault change | **Closed 2026-11-29:** `kif-vault-20261129T193934Z.snap.gpg`, newer than the last change, restored in the DR |
| T5 | **The Vault host is not rebuildable from the repository** (ADR-007 item 8): `vault.hcl` and the package version are only on the host. The systemd unit is the package default | Yes (for phase 4) | `vault-server` role and `16-vault-server.yml`: HashiCorp apt package pinned and held at 2.2.2-1, `vault.hcl` template (renders byte-identical to the live file), directories and ownership, `/etc/hosts` entry, TLS from an operator-supplied directory | **Closed 2026-11-28.** First operator `--check --diff` on the host: `changed=3`, one a real bug (the apt suite came from the Mint codename `zena`, a suite HashiCorp does not publish). After the fix: `changed=1`, only the intended package hold; configuration, TLS, directories and service all `ok`, so the role describes the live host |
| T6 | **The KIF CA private key and the Vault TLS key had no off-host copy.** A full scan of every disk (2026-11-27, `sudo`, null-delimited, self-checked by finding the live key) found them only on the host NVMe: the CA working directory `/root/kif-pki/` (CA key passphrase-protected), the live `/opt/vault/tls/`, and Timeshift snapshots on the same disk. The first version of the scan reported nothing, because `xargs` without `-0` aborts silently on a filename containing a quote; the self-check now makes that a failure, not a clean result | Yes (for phase 4) | Encrypted archive on the USB disk: `kif-dr/kif-host-pki-20261128.tar.gpg` (`root/kif-pki`, `opt/vault/tls`, `etc/vault.d`; SHA-256 `c67b08fa…4e60f5`), encrypted to the KIF DR backup key. CA key passphrase verified against the CA certificate and stored in KeePassXC (`KIF Internal Root CA key`) | **Closed 2026-11-28.** Restore proven: the USB copy of the private key, imported alone into an empty keyring, decrypted the archive and listed all 16 entries |
| T12 | All off-host copies (Vault snapshot, DR key, host PKI archive, KeePassXC) are on **one** USB disk | No | A second copy in another place (second disk, kept elsewhere) | Open |
| T13 | The DR private key's only copies are this host's keyring and the USB disk. Its passphrase is in KeePassXC (`KIF DR backup gpg key`) | No | Covered by T12 | Noted |
| T14 | **Terraform could not create a load balancer.** `load_balancer_vm` referred to `each.value.launch_memory`, which the variable type does not have; any create request failed at plan time ("Unsupported attribute"). `terraform validate` passed, so it went unnoticed | Yes | Use `each.value.memory`; a plan with a create request now succeeds (`1 to add`) | **Closed 2026-11-28** |
| T15 | **The load balancer script refused to rebuild the recorded load balancers.** Their frontend addresses `10.97.3.11` and `.12` were "reserved" for everyone, including the VMs that own them | Yes | `LB_REBUILD=1` allows exactly the recorded address for that name, nothing else; VIP still never allowed. 8 tests | **Closed 2026-11-28** |
| T16 | **A rebuilt load balancer would have had no SSH key** (the node script injects it with cloud-init, the load balancer script did not), so `02-load-balancers.yml` could not configure it | Yes | Same cloud-init key injection as the nodes; tested | **Closed 2026-11-28** |
| T17 | **Every playbook would fail after a rebuild with "REMOTE HOST IDENTIFICATION HAS CHANGED"**: `host_key_checking = True` and `known_hosts` holds the old keys | Yes | `scripts/dr/trust-host-keys.sh` reads each new VM's host key over `multipass exec` (not over SSH, so nothing is trusted on first use) and pins it. Live test against a temporary known_hosts: 7 keys pinned, strict SSH to all 7 succeeded. It also caught its own bug (`multipass exec` read the loop's stdin, pinning only the first VM) | **Closed 2026-11-28** |
| T18 | **`terraform apply` on an empty state would fail on the workers**: they launched at 1G and `node_memory` then resized them to 1536M, a drain-based resize that needs `KIF_RESIZE_CONFIRM` and a running cluster | Yes | Workers launch at their running size (`launch_memory = memory`); a test enforces it for every node. Also: `20-destroy.sh` is re-runnable, so a multipassd 1.17.2 crash on `multipass stop` (as on 2026-11-22) is recovered by `sudo snap restart multipass` and running it again | **Closed 2026-11-29** |
| T19 | **No VM could launch**: `multipass-node.sh` and `multipass-load-balancer.sh` wrote cloud-init to a `mktemp` file in `/tmp`, which the multipass snap cannot read ("Could not load cloud-init configuration: bad file") | Yes (found live) | Cloud-init is passed on stdin (`--cloud-init -`) | **Closed 2026-11-29** |
| T20 | **Parallel launches failed**: Terraform launched 5 VMs at once and they raced on multipass's `qemu-img` AppArmor profile ("Cannot resize instance image ... Permission denied"); 2 of 5 survived | Yes (found live) | `terraform apply -parallelism=1` in `30-rebuild.sh` | **Closed 2026-11-29** |
| T21 | **The rebuilt load balancer had no `eth1`**: the Ubuntu 26.04.1 image names the frontend NIC `ens4`, and keepalived is configured for `eth1` | Yes (found live) | netplan matches the frontend NIC by MAC and renames it `eth1`; tested | **Closed 2026-11-29** |
| T22 | **Only the first load balancer was rebuilt**: `multipass exec` inside the script read the rest of the rebuild loop's stdin (as T17) | Yes (found live) | The loop reads on fd 3; existing load balancers are skipped, so the phase is re-runnable | **Closed 2026-11-29** |
| T23 | **`11-time-sync.yml` failed on a fresh rebuild**: its post-checks wait for an API server and etcd that do not exist until phase 3 | Yes (found live) | `time_sync_verify_cluster=false` in phase 2; default unchanged | **Closed 2026-11-29** |
| T24 | **`kubeadm init` refused: port 10250 in use**: kubelet 1.36 runs standalone without a config after `01-common.yml` starts it. The failed run also left the decrypted cluster PKI in `/dev/shm` for about 20 minutes (operator-only tmpfs; shredded when found) | Yes (found live) | Stop kubelet before `kubeadm init` / `kubeadm join` on uninitialised nodes (17, 07, 08); phases 3 and 4 shred decrypted material on any exit | **Closed 2026-11-29** |
| T7 | The load balancers are not in the Terraform lifecycle, and `multipass-load-balancer.sh` has no destroy action: they are deleted with `multipass delete --purge` and rebuilt with the script's `create` | No | Phase 1–2 commands above | Noted |
| T8 | kubeadm drops the API audit flags on rebuild | No | Phase 3 step 7 | Noted |
| T9 | Unknown whether add-on playbooks must run again after an etcd restore (their objects are restored, their pods are not) | No | Decide during the run; record | **Answered 2026-11-29:** no. Cilium and every add-on came back from etcd; `06-cilium.yml` was not needed |
| T10 | Vault Kubernetes auth survives only if T1 is closed (same CA and signing key) | — | Follows from T1 | Noted |
| T11 | etcd snapshots on the NFS export hold every Secret unencrypted, readable only by root on the host | No | Accepted for the lab; same trust as the host that runs Vault | Noted |

## 9. Results, 2026-11-29

Full DR with Vault included, operator present throughout. Run directory
`~/.local/share/kubernetes-in-finance/dr-runs/20261129T194000Z/`
(preflight, before/after state, every command with its time, test logs).

**Outcome: RECOVERED.** `compare-state.py` passed every check: the same
cluster CA and service-account key, 5/5 nodes Ready under the same names,
every object of 18 kinds present (no losses; Secrets 8 to 13 from new
kubeadm bootstrap tokens), the same access model, Vault unsealed at 2.2.2,
15/15 monitoring targets up. The live tests passed: admission guard 27
cases, grant reaper, Vault Kubernetes login from a pod (200 / 403), API
through the VIP. Restored objects kept their age (control1's Node 24 days,
the grant-reaper CronJob 42 h), so this was a restore, not a re-install.

| Objective | Target | Measured (from "go", 19:50:55Z) | |
|---|---|---|---|
| RTO: API through the VIP | 2 h | 50 min 6 s (ready by 20:41:01Z) | Met |
| RTO: workloads Ready, guard and reaper active | 2 h 30 min | 53 min 52 s (all nodes Ready 20:44:47Z) | Met |
| RTO: Vault unsealed, logins work | 3 h | 60 min 19 s (20:51:14Z) | Met |
| RPO: cluster state | 1 h | 14 min 33 s (snapshot 19:36:22Z) | Met |
| RPO: Vault | Newer than last change | 0 (backup 19:39:34Z; last change 2026-11-28T00:15Z) | Met |

The times include diagnosing and fixing six defects mid-run (T19–T24), none
of which a dry run could show: they live in multipass, the Ubuntu image,
kubelet and stdin handling. With those fixed, phases 2 and 3 ran in
1 min 53 s and 8 min 13 s on their final attempts.

Observation: jobs in flight at the snapshot fail once after a restore. Two
grant-reaper runs ended `DeadlineExceeded`: one started 3 s before the
19:36:22Z snapshot (its pod went with the old VMs), and one started at
20:41:12Z, when the restored API was up but no worker had rejoined. Every
run since completed. Harmless here (the reaper runs every 5 minutes); a
workload whose jobs must not be lost would need its own check after a
restore.

Still open: T12 (a second off-site copy of the USB contents), and phase 6
close-out: remove `/opt/vault/*.dr-20261129T195039Z` and
`/etc/vault.d/vault.hcl.dr-20261129T195039Z` once the restored Vault has
run cleanly for a day.
