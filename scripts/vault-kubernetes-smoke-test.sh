#!/usr/bin/env bash
# Redaction-safe smoke test for Vault Kubernetes authentication.
set -euo pipefail

KUBECONFIG_PATH="${KUBECONFIG:-$HOME/.kube/kubernetes-in-finance.conf}"
NAMESPACE="${VAULT_TEST_NAMESPACE:-debug-system}"
CA_FILE="${VAULT_INTERNAL_CA_FILE:-/usr/local/share/ca-certificates/kif-internal-root-ca.crt}"
VAULT_ADDR_VALUE="${VAULT_ADDR:-https://vault.kif.io:8200}"
VAULT_ROLE="${VAULT_KUBERNETES_ROLE:-prod-debug}"
SERVICE_ACCOUNT="${VAULT_TEST_SERVICE_ACCOUNT:-prod-debug-sa}"
APP_PATH="${VAULT_APP_PATH:-production-debug/application/smoke-test}"
# 200 when the secret exists. 404 proves read access to a path with no secret
# yet: KV answers 403, not 404, where the policy denies.
APP_EXPECTED_STATUS="${VAULT_APP_EXPECTED_STATUS:-200}"
DB_PATH="${VAULT_DB_PATH:-production-debug/database/smoke-test}"
# Chainguard curl (shell variant): signed and pinned, no jq (ADR-012).
TEST_IMAGE="${VAULT_TEST_IMAGE:-cgr.dev/chainguard/curl@sha256:7f5553fea6f568b1a08d2431ddb52daeaba0b457a40a8a27dda098fde8b81646}"
[[ "$VAULT_ROLE" =~ ^[a-z0-9-]+$ ]] || { echo "invalid Vault role name: $VAULT_ROLE" >&2; exit 2; }
NAME="vault-kubernetes-smoke-$(date +%s)"
CA_CONFIGMAP="${NAME}-ca"

die() { echo "ERROR: $*" >&2; exit 1; }
command -v kubectl >/dev/null || die "kubectl is required"
[[ -r "$KUBECONFIG_PATH" ]] || die "kubeconfig is not readable: $KUBECONFIG_PATH"
[[ -r "$CA_FILE" ]] || die "internal CA is not readable: $CA_FILE"

cleanup() {
  status=$?
  if [[ "$status" -ne 0 ]] && kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" get pod "$NAME" >/dev/null 2>&1; then
    echo "Smoke test failed; pod output before cleanup:" >&2
    kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" logs "$NAME" >&2 || true
  fi
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" delete pod "$NAME" --ignore-not-found --wait=false >/dev/null 2>&1 || true
  kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" delete configmap "$CA_CONFIGMAP" --ignore-not-found >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "Creating temporary CA ConfigMap and smoke-test pod..."
kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" create configmap "$CA_CONFIGMAP" \
  --from-file=ca.crt="$CA_FILE" >/dev/null

kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" create -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: ${NAME}
  labels:
    app.kubernetes.io/name: vault-kubernetes-smoke
    # Tenant namespaces allow Vault egress only to labelled clients (ADR-010).
    kif.io/vault-client: "true"
spec:
  restartPolicy: Never
  serviceAccountName: ${SERVICE_ACCOUNT}
  securityContext:
    seccompProfile:
      type: RuntimeDefault
  automountServiceAccountToken: true
  containers:
    - name: test
      # Signed and pinned (ADR-012), so it also runs in tenant namespaces.
      image: ${TEST_IMAGE}
      imagePullPolicy: IfNotPresent
      env:
        - name: VAULT_ROLE
          value: "${VAULT_ROLE}"
        - name: VAULT_ADDR_VALUE
          value: "${VAULT_ADDR_VALUE}"
        - name: APP_PATH
          value: "${APP_PATH}"
        - name: APP_EXPECTED_STATUS
          value: "${APP_EXPECTED_STATUS}"
        - name: DB_PATH
          value: "${DB_PATH}"
      command: ["/bin/bash", "-c"]
      args:
        - |
          set -euo pipefail
          jwt="\$(cat /var/run/secrets/kubernetes.io/serviceaccount/token)"
          # No jq in the image. The JWT is base64url and the role is checked
          # by the script, so neither needs JSON escaping.
          response="\$(curl --fail-with-body --silent --show-error --cacert /etc/kif-ca/ca.crt --request POST --data "{\\"role\\":\\"\$VAULT_ROLE\\",\\"jwt\\":\\"\$jwt\\"}" "\${VAULT_ADDR_VALUE}/v1/auth/kubernetes/login")"
          token="\$(printf '%s' "\$response" | sed -n 's/.*"client_token":"\\([^"]*\\)".*/\\1/p')"
          lease="\$(printf '%s' "\$response" | sed -n 's/.*"lease_duration":\\([0-9]*\\).*/\\1/p')"
          policies="\$(printf '%s' "\$response" | sed -n 's/.*"token_policies":\\(\\[[^]]*\\]\\).*/\\1/p')"
          test -n "\$token" && test -n "\$lease"
          echo "authenticated=true lease_duration=\$lease policies=\$policies"
          app_status="\$(curl --silent --output /dev/null --write-out '%{http_code}' --cacert /etc/kif-ca/ca.crt --header "X-Vault-Token: \$token" "\${VAULT_ADDR_VALUE}/v1/secret/data/\${APP_PATH}")"
          db_status="\$(curl --silent --output /dev/null --write-out '%{http_code}' --cacert /etc/kif-ca/ca.crt --header "X-Vault-Token: \$token" "\${VAULT_ADDR_VALUE}/v1/secret/data/\${DB_PATH}")"
          echo "application_path_http_status=\$app_status"
          echo "database_path_http_status=\$db_status"
          test "\$app_status" = "\$APP_EXPECTED_STATUS"
          test "\$db_status" = 403
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        runAsNonRoot: true
        runAsUser: 10001
        capabilities:
          drop: ["ALL"]
      volumeMounts:
        - name: kif-ca
          mountPath: /etc/kif-ca
          readOnly: true
        - name: tmp
          mountPath: /tmp
  volumes:
    - name: kif-ca
      configMap:
        name: ${CA_CONFIGMAP}
    - name: tmp
      emptyDir: {}
EOF

for _ in {1..180}; do
  phase="$(kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" get pod "$NAME" -o jsonpath='{.status.phase}')"
  case "$phase" in
    Succeeded) break ;;
    Failed) echo "Smoke test pod failed" >&2; exit 1 ;;
  esac
  sleep 1
done
[[ "${phase:-}" == Succeeded ]] || { echo "Smoke test timed out" >&2; exit 1; }
kubectl --kubeconfig "$KUBECONFIG_PATH" -n "$NAMESPACE" logs "$NAME"
echo "Vault Kubernetes smoke test passed; temporary resources will be removed."
