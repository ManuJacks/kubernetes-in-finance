# Runbook: Kubernetes certificate renewal

Alerts: `CertificateExpiringSoon` (ticket, 30 days), `CertificateExpiryImminent`
(page, 7 days), `CertificateExpiryUnknown` (ticket). Rules in
`monitoring/prometheus/rules/certificates.yml`; record
[CHG-2026-12-08-certificate-expiry-alerts](../changes/CHG-2026-12-08-certificate-expiry-alerts.md).
Vault's TLS certificate has its own alert and runbook
([VAULT_RECOVERY_AND_ROTATION](../security/VAULT_RECOVERY_AND_ROTATION.md)).

## What is watched

The `kif-cert-expiry` user timer on the host runs
`monitoring/collectors/cert-expiry-metrics.py` every 6 hours. It reads only
expiry dates:

| `host` label | `cert` label | What it is | Renewed by |
|---|---|---|---|
| `tf-ha-control1..3` | `pki/*.crt`, `pki/etcd/*.crt` | kubeadm's serving and client certificates (API server, etcd, front-proxy) and the CAs | `kubeadm certs renew` (below); the CAs: a separate plan |
| `tf-ha-control1..3` | `controller-manager.conf`, `scheduler.conf`, `super-admin.conf` | kubeadm's kubeconfigs | `kubeadm certs renew` (below) |
| `tf-ha-control1..3` | `admin.conf` | The node's admin kubeconfig, in `kif:platform-admins` | `kubeadm certs renew`, which keeps the subject (verify, below) |
| `engineering-host` | `kubeconfig` | `~/.kube/kubernetes-in-finance.conf`, used by Ansible and the DR scripts | Minted again (below) |

Kubelet client certificates rotate themselves and are not watched.

See what is due:

```bash
curl -s http://127.0.0.1:9090/api/v1/query \
  --data-urlencode 'query=sort((kif_certificate_expiry_timestamp_seconds - time()) / 86400)' \
  | jq -r '.data.result[:10][] | "\(.value[1] | tonumber | floor) days  \(.metric.host)  \(.metric.cert)"'
```

## kubeadm certificates on a control plane

Renewal restarts the control-plane components, so this is a change on the
API path: open a change record, check the error budget, take an etcd
snapshot first, and renew **one control plane at a time**. Not yet rehearsed
in this lab: rehearse it on one node well before the ticket's 30 days run
out. A `kubeadm upgrade` renews these certificates as well.

```bash
cd ~/Code/kubernetes-in-finance && export ANSIBLE_CONFIG=ansible/ansible.cfg
ansible tf-ha-control1 -b -a 'systemctl start etcd-backup.service'
ansible tf-ha-control1 -b -a 'kubeadm certs check-expiration'
ansible tf-ha-control1 -b -a 'kubeadm certs renew all'
```

The components read their certificates at start. Restart each static pod
by moving its manifest out and back (the kubelet checks every 20 s), one at
a time, waiting for it to be Running again before the next:

```bash
N=tf-ha-control1
for c in etcd kube-apiserver kube-controller-manager kube-scheduler; do
  ansible $N -b -m shell -a "mv /etc/kubernetes/manifests/$c.yaml /root/ && sleep 30 && mv /root/$c.yaml /etc/kubernetes/manifests/"
  kubectl -n kube-system wait --for=condition=Ready "pod/$c-$N" --timeout=180s || break
done
```

Then check, before moving to the next node:

```bash
ansible $N -b -a 'kubeadm certs check-expiration'              # a year ahead
ansible $N -b -a 'kubectl --kubeconfig /etc/kubernetes/admin.conf auth whoami'
#   Groups must include kif:platform-admins (see the README, "Cluster administrator identity")
kubectl get nodes                                               # all Ready
```

## The host kubeconfig

Mint a new one for `kif-owner` in `kif:platform-admins`. The commands write
to files, so nothing secret is printed:

```bash
ansible tf-ha-control1 -b -m shell -a '
  umask 077
  kubectl --kubeconfig /etc/kubernetes/admin.conf -n kube-system get cm kubeadm-config \
    -o jsonpath="{.data.ClusterConfiguration}" > /root/cc.yaml
  kubeadm kubeconfig user --config /root/cc.yaml \
    --client-name kif-owner --org kif:platform-admins --validity-period 8760h > /root/kif-owner.conf
  rm -f /root/cc.yaml'
ansible tf-ha-control1 -b -m fetch -a "src=/root/kif-owner.conf dest=$HOME/.kube/kif-owner.conf flat=yes"
ansible tf-ha-control1 -b -a 'shred -u /root/kif-owner.conf'
K=~/.kube/kif-owner.conf; chmod 600 $K
kubectl --kubeconfig $K config rename-context "$(kubectl --kubeconfig $K config current-context)" kubernetes-admin@kubernetes
kubectl --kubeconfig $K config set-cluster "$(kubectl --kubeconfig $K config view -o jsonpath='{.clusters[0].name}')" --server=https://10.97.3.100:6443
kubectl --kubeconfig $K auth whoami && kubectl --kubeconfig $K get nodes
install -m 600 $K ~/.kube/kubernetes-in-finance.conf && shred -u $K
```

The context name is the one `scripts/dr/lib.sh` expects.

## After renewing

Read the dates again rather than wait up to 6 hours; the alerts resolve
within 10 minutes:

```bash
systemctl --user start kif-cert-expiry.service
```

## CertificateExpiryUnknown

A host has not been read for 2 days, so its expiry alerts may be out of date.

```bash
systemctl --user status kif-cert-expiry.timer kif-cert-expiry.service
journalctl --user -u kif-cert-expiry.service -n 20
grep success ~/.local/share/kubernetes-in-finance/monitoring/textfile/cert_expiry.prom
```

The journal names each host that failed and why (`ssh exited 255`: the VM is
down or unreachable; `ssh exited 1`: `sudo -n` refused). A host that is
down keeps its last dates, so nothing is lost while it is repaired. If the
timer is missing, re-run playbook 13.
