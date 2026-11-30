#!/usr/bin/env bash
# tenant-onboarding.sh: prove that a tenant onboarded through the golden path
# (ADR-010) gets exactly the platform's guarantees, live on the cluster.
#
#   scripts/drills/tenant-onboarding.sh <namespace> [<other-tenant-namespace>]
#
# Checks, each PASS or FAIL:
#   1. Pod Security: a privileged pod is rejected (server-side dry run).
#   2. Quota: the namespace has the platform quota and default limits.
#   3. RBAC: the owning team's group can manage workloads here, and cannot
#      touch other tenants, RBAC, quotas, network policy or the namespace.
#   4. Network: the compromised-workload drill reports CONTAINED here.
#   5. Vault, if the tenant asked for it: service account "app" logs in, may
#      read its own path (404: allowed, no secret yet) and not another
#      tenant's (403).
#
# Creates only short-lived pods (the drill's attacker, the Vault smoke pod),
# removed on exit. Exit 0 when every check passes.
set -euo pipefail

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/kubernetes-in-finance.conf}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
NS="${1:-}"
OTHER="${2:-app-team-a}"
[[ "$NS" =~ ^app-[a-z0-9-]+$ ]] || { echo "usage: $0 app-<tenant> [other-tenant-namespace]" >&2; exit 2; }
[ "$NS" != "$OTHER" ] || { echo "the other tenant must differ from $NS" >&2; exit 2; }
kubectl get namespace "$NS" >/dev/null
TENANT="$(kubectl get namespace "$NS" -o jsonpath='{.metadata.labels.kif\.io/tenant}')"
GROUP="kif:tenant:${TENANT}"
AS=(--as "drill-user@${TENANT}" --as-group "$GROUP")

failed=0
check() { # check <name> <expected> <observed>
    local result=PASS
    [ "$2" = "$3" ] || { result=FAIL; failed=1; }
    printf '| %s | %s | %s | %s |\n' "$result" "$1" "$2" "$3"
}

echo "Tenant $TENANT, namespace $NS, team group $GROUP"
echo
printf '| Result | Check | Expected | Observed |\n|---|---|---|---|\n'

# 1. Pod Security restricted, enforced by the API server.
# The image is signed and pinned, so only Pod Security can be the reason.
PROBE_IMAGE="cgr.dev/chainguard/busybox@sha256:d913e1aa85f68b3cefe65e44e4f3319ef078aed887f4301f49bf3c3ee999ecad"
if out="$(kubectl -n "$NS" run psa-probe --image="$PROBE_IMAGE" --restart=Never --dry-run=server \
     --overrides='{"spec":{"containers":[{"name":"psa-probe","image":"'"$PROBE_IMAGE"'","securityContext":{"privileged":true}}]}}' 2>&1)"; then
    observed=admitted
elif grep -q 'violates PodSecurity' <<<"$out"; then
    observed="rejected by Pod Security"
else
    observed="rejected (other: ${out:0:80})"
fi
check "Privileged pod" "rejected by Pod Security" "$observed"

# 1b. Image verification (ADR-012): opted in, and an unsigned image is
# flagged (warn mode) or refused (enforce mode), following the live policy.
check "Image verification label" "true" "$(kubectl get namespace "$NS" -o jsonpath='{.metadata.labels.policy\.sigstore\.dev/include}')"
mode="$(kubectl get clusterimagepolicy chainguard-images -o jsonpath='{.spec.mode}' 2>/dev/null || echo missing)"
if err="$(kubectl -n "$NS" run sig-probe --image=docker.io/nginxinc/nginx-unprivileged:1.27-alpine --restart=Never --dry-run=server \
     --overrides='{"spec":{"securityContext":{"runAsNonRoot":true,"runAsUser":65532,"seccompProfile":{"type":"RuntimeDefault"}},"containers":[{"name":"sig-probe","image":"docker.io/nginxinc/nginx-unprivileged:1.27-alpine","securityContext":{"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]}}}]}}' 2>&1 >/dev/null)"; then
    grep -qi warning <<<"$err" && observed="admitted with warning" || observed=admitted
else
    observed=rejected
fi
if [ "$mode" = warn ]; then expected="admitted with warning"; else expected=rejected; fi
check "Unsigned image (policy mode: $mode)" "$expected" "$observed"

# 2. Quota and default limits.
check "ResourceQuota tenant-quota" present "$(kubectl -n "$NS" get resourcequota tenant-quota -o name >/dev/null 2>&1 && echo present || echo missing)"
check "LimitRange tenant-defaults" present "$(kubectl -n "$NS" get limitrange tenant-defaults -o name >/dev/null 2>&1 && echo present || echo missing)"

# 3. RBAC for the owning team (impersonated; nothing is created).
can() { kubectl auth can-i "$@" "${AS[@]}" 2>/dev/null || true; }
check "Team: create deployments in $NS"        yes "$(can create deployments.apps -n "$NS")"
check "Team: read secrets in $NS"              yes "$(can get secrets -n "$NS")"
check "Team: create deployments in $OTHER"     no  "$(can create deployments.apps -n "$OTHER")"
check "Team: read secrets in $OTHER"           no  "$(can get secrets -n "$OTHER")"
check "Team: create rolebindings in $NS"       no  "$(can create rolebindings.rbac.authorization.k8s.io -n "$NS")"
check "Team: change the quota in $NS"          no  "$(can update resourcequotas -n "$NS")"
check "Team: change network policy in $NS"     no  "$(can update ciliumnetworkpolicies.cilium.io -n "$NS")"
check "Team: relabel namespace $NS"            no  "$(can patch namespaces/"$NS")"
check "Team: read secrets in debug-system"     no  "$(can get secrets -n debug-system)"

# "edit" allows Kubernetes NetworkPolicy; the tenant guard must refuse it,
# or an allow-all policy would reopen the default deny. Dry run: admission
# runs, nothing is stored.
if kubectl -n "$NS" "${AS[@]}" create --dry-run=server -f - >/dev/null 2>&1 <<YAML
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: drill-allow-all-egress
spec:
  podSelector: {}
  policyTypes: ["Egress"]
  egress:
    - to:
        - ipBlock:
            cidr: 0.0.0.0/0
YAML
then observed=admitted; else observed=rejected; fi
check "Team: allow-all NetworkPolicy in $NS"   rejected "$observed"

# 4. Network containment: the same drill as ADR-008, run in this tenant.
echo
echo "Network containment (compromised-workload drill in $NS):"
if TENANT_NS="$NS" OTHER_NS="$OTHER" "$ROOT/scripts/drills/compromised-workload.sh" >"${TMPDIR:-/tmp}/tenant-drill.$$" 2>&1; then
    observed=CONTAINED
else
    observed="NOT CONTAINED"
fi
sed -n '/^| Result/,/^$/p' "${TMPDIR:-/tmp}/tenant-drill.$$" | sed 's/^/  /'
rm -f "${TMPDIR:-/tmp}/tenant-drill.$$"
printf '| Result | Check | Expected | Observed |\n|---|---|---|---|\n'
check "Compromised-workload drill" CONTAINED "$observed"

# 5. Vault, only for tenants that asked for it.
if kubectl -n "$NS" get cnp tenant-to-vault >/dev/null 2>&1; then
    if VAULT_TEST_NAMESPACE="$NS" VAULT_TEST_SERVICE_ACCOUNT=app \
       VAULT_KUBERNETES_ROLE="tenant-$NS" \
       VAULT_APP_PATH="tenants/$NS/smoke-test" VAULT_APP_EXPECTED_STATUS=404 \
       VAULT_DB_PATH="tenants/$OTHER/smoke-test" \
       "$ROOT/scripts/vault-kubernetes-smoke-test.sh" >/dev/null 2>&1; then
        observed="login; own 404, other 403"
    else
        observed="failed (run scripts/vault-kubernetes-smoke-test.sh with the same variables to see why)"
    fi
    check "Vault as $NS/app" "login; own 404, other 403" "$observed"
else
    echo "| SKIP | Vault | tenant did not ask for Vault | - |"
fi

echo
if [ "$failed" -eq 0 ]; then
    echo "ONBOARDED: $NS has every platform guarantee."
else
    echo "NOT ONBOARDED: at least one check failed."
fi
exit "$failed"
