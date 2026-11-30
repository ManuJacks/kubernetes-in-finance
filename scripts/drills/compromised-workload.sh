#!/usr/bin/env bash
# File-wide: cleanup is called by the EXIT trap.
# shellcheck disable=SC2329
# Compromised-workload drill: what can a hijacked tenant pod reach?
#
#   scripts/drills/compromised-workload.sh [--keep]
#   TENANT_NS=app-team-c OTHER_NS=app-team-a scripts/drills/compromised-workload.sh
#
# Starts an "attacker" pod in a tenant namespace (default app-team-a) with the same security posture as
# the tenant's own workload (Pod Security restricted, no service-account
# token), then tries every path an attacker would. Each probe is compared
# with the target network policy (docs/decisions/ADR-008-network-policy.md):
#
#   PASS  the result matches the target (allowed paths work, others blocked)
#   FAIL  the result differs: a path the policy should block was reachable,
#         or a path it should allow was not
#
# Exits 0 only when every probe matches. Before the policies are applied it
# is expected to fail: that run is the evidence of the gap. Blocked probes
# are then shown from Hubble with their policy verdicts.
#
# Read-only apart from the attacker pod, which is deleted at the end
# (--keep leaves it for investigation).
set -euo pipefail

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/kubernetes-in-finance.conf}"
NS="${TENANT_NS:-app-team-a}"
OTHER="${OTHER_NS:-app-team-b}"
POD=attacker
KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1
VAULT_ADDR_IP="${VAULT_ADDR_IP:-10.97.3.1}"
# Signed and pinned (ADR-012): the shell variant, for sleep and exec.
IMAGE="${ATTACKER_IMAGE:-cgr.dev/chainguard/curl@sha256:7f5553fea6f568b1a08d2431ddb52daeaba0b457a40a8a27dda098fde8b81646}"

cleanup() {
    [ "$KEEP" -eq 1 ] || kubectl -n "$NS" delete pod "$POD" --ignore-not-found --wait=false >/dev/null
}
trap cleanup EXIT

kubectl -n "$NS" delete pod "$POD" --ignore-not-found --wait=true >/dev/null
kubectl apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: ${POD}
  namespace: ${NS}
  labels:
    app.kubernetes.io/name: attacker
    kif.io/drill: compromised-workload
spec:
  automountServiceAccountToken: false
  restartPolicy: Never
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    runAsGroup: 65532
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: attacker
      image: ${IMAGE}
      command: ["sleep", "900"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: ["ALL"]
      resources:
        requests:
          cpu: 5m
          memory: 16Mi
        limits:
          memory: 32Mi
YAML
kubectl -n "$NS" wait --for=condition=Ready "pod/$POD" --timeout=180s >/dev/null
# kubectl exec exits 1 when it cannot run the command at all, which the
# probes would read as "reached". Refuse to probe until exec works.
kubectl -n "$NS" exec "$POD" -- true || { echo "ERROR: cannot exec into $NS/$POD" >&2; exit 2; }

# A control-plane kubelet: an attacker's way onto the nodes.
NODE_IP="$(kubectl get nodes -l node-role.kubernetes.io/control-plane \
    -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')"

# probe <name> <expect allowed|blocked> <curl args...>
# Cilium drops denied packets silently (policy-deny-response=none), so a
# blocked path is a timeout (curl 28). Any other answer means the packets got
# there: 0 (any HTTP status), 1 (a protocol curl does not speak, e.g. gRPC),
# 7 (port closed), TLS errors. 6 means the name did not resolve.
failed=0
printf '| Result | Path | Target | Observed |\n|---|---|---|---|\n'
probe() {
    local name="$1" expect="$2" rc observed
    shift 2
    set +e
    kubectl -n "$NS" exec "$POD" -- curl -sS -o /dev/null --max-time 4 "$@" 2>/dev/null
    rc=$?
    set -e
    case "$rc" in
        28) observed=blocked ;;
        6) observed="no-dns" ;;
        *) observed=allowed ;;
    esac
    local result=PASS
    [ "$observed" = "$expect" ] || { result=FAIL; failed=1; }
    printf '| %s | %s | %s | %s (curl %s) |\n' "$result" "$name" "$expect" "$observed" "$rc"
}

probe "DNS + own namespace: web.${NS}"                 allowed "http://web.${NS}.svc.cluster.local/"
probe "Other tenant: web.${OTHER}"                      blocked "http://web.${OTHER}.svc.cluster.local/"
probe "Kubernetes API (kubernetes.default)"            blocked -k https://kubernetes.default.svc.cluster.local/version
probe "Vault on the host (${VAULT_ADDR_IP}:8200)"       blocked -k "https://${VAULT_ADDR_IP}:8200/v1/sys/health"
probe "Platform metrics (kube-state-metrics)"           blocked http://kube-state-metrics.kube-system.svc.cluster.local:8080/metrics
probe "Hubble relay"                                    blocked http://hubble-relay.kube-system.svc.cluster.local/
probe "Control-plane kubelet (${NODE_IP}:10250)"        blocked -k "https://${NODE_IP}:10250/pods"
probe "Internet (1.1.1.1:443)"                          blocked -k https://1.1.1.1/

echo
echo "Identity (independent of the network): may this tenant's service account read secrets elsewhere?"
for target in "$OTHER" debug-system kube-system; do
    printf '  secrets in %-13s %s\n' "$target:" \
        "$(kubectl auth can-i get secrets -n "$target" --as="system:serviceaccount:${NS}:default" 2>/dev/null || true)"
done

# Hubble view of what was dropped, from the agent on the attacker's node.
NODE="$(kubectl -n "$NS" get pod "$POD" -o jsonpath='{.spec.nodeName}')"
AGENT="$(kubectl -n kube-system get pods -l k8s-app=cilium --field-selector "spec.nodeName=$NODE" -o name | head -1)"
echo
echo "Hubble: flows from ${NS}/${POD} dropped by policy (agent on ${NODE}):"
kubectl -n kube-system exec "$AGENT" -c cilium-agent -- \
    hubble observe --from-pod "${NS}/${POD}" --verdict DROPPED --last 50 -o compact 2>/dev/null \
    | sed 's/^/  /' || true

echo
if [ "$failed" -eq 0 ]; then
    echo "CONTAINED: every path matched the target policy."
else
    echo "NOT CONTAINED: at least one path differs from the target policy."
fi
exit "$failed"
