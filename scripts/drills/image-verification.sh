#!/usr/bin/env bash
# image-verification.sh: prove that opted-in namespaces only run images with
# a trusted Sigstore signature (ADR-012, CHG-2026-11-30-image-verification).
#
#   scripts/drills/image-verification.sh
#
# Works in a throwaway namespace (kif-image-drill, opted in, Pod Security
# restricted), removed on exit. Every pod is a server-side dry run: admission
# runs, nothing is stored. Checks:
#   1. A signed Chainguard image by digest: admitted, no warning.
#   2. A signed production-debug release by digest: admitted, no warning.
#   3. A tag is resolved to the digest that was verified.
#   4. An image no policy trusts (unsigned): a warning in warn mode,
#      rejected in enforce mode. The expected result follows the live mode.
#   5. A real signature from the wrong signer: rejected. Uses a temporary
#      enforce-mode policy that claims Flux's image must be signed by
#      Chainguard; Flux signs its own, so the identity does not match.
set -euo pipefail

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/kubernetes-in-finance.conf}"
NS=kif-image-drill
CHAINGUARD="cgr.dev/chainguard/nginx@sha256:d239032a6d1b60f24b60dc3366fcd4130e27b1a8f6c0c112c234b88db09755b9"
RELEASE="ghcr.io/manujacks/production-debug@sha256:188d56d5a8e3f1584fffaa0fca8b06af38218066ab1e415fb720c3412aff914f"
TAGGED="cgr.dev/chainguard/nginx:latest"
UNSIGNED="docker.io/nginxinc/nginx-unprivileged:1.27-alpine"
WRONG_SIGNER="ghcr.io/fluxcd/source-controller:v1.9.2"
OUT="$(mktemp -d)"

# shellcheck disable=SC2329  # called by the EXIT trap
cleanup() {
    kubectl delete clusterimagepolicy drill-wrong-signer --ignore-not-found >/dev/null 2>&1 || true
    kubectl delete namespace "$NS" --ignore-not-found --wait=false >/dev/null 2>&1 || true
    rm -rf "$OUT"
}
trap cleanup EXIT

kubectl -n cosign-system rollout status deploy/policy-controller-webhook --timeout=60s >/dev/null
mode="$(kubectl get clusterimagepolicy chainguard-images -o jsonpath='{.spec.mode}')"
mode="${mode:-enforce}"

kubectl apply -f - >/dev/null <<YAML
apiVersion: v1
kind: Namespace
metadata:
  name: ${NS}
  labels:
    policy.sigstore.dev/include: "true"
    pod-security.kubernetes.io/enforce: restricted
YAML

# try <name> <image>: dry-run a restricted pod; sets $result and $warned.
try() {
    local name="$1" image="$2"
    if kubectl -n "$NS" create --dry-run=server -o jsonpath='{.spec.containers[0].image}' -f - \
         >"$OUT/$name.out" 2>"$OUT/$name.err" <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: ${name}
spec:
  securityContext:
    runAsNonRoot: true
    runAsUser: 65532
    seccompProfile: {type: RuntimeDefault}
  containers:
    - name: c
      image: ${image}
      securityContext:
        allowPrivilegeEscalation: false
        capabilities: {drop: ["ALL"]}
YAML
    then result=admitted; else result=rejected; fi
    if grep -qi 'warning' "$OUT/$name.err"; then warned=yes; else warned=no; fi
}

failed=0
check() { # check <name> <expected> <observed> [detail]
    local r=PASS
    [ "$2" = "$3" ] || { r=FAIL; failed=1; }
    printf '| %s | %s | %s | %s |\n' "$r" "$1" "$2" "$3${4:+ ($4)}"
}
reason() { grep -oiE '(no matching signatures|no signatures found|none of the expected identities matched|no matching policies|failed policy: [a-z-]+)[^"]{0,60}' "$OUT/$1.err" | head -1 || true; }

echo "Image verification drill, policy mode: $mode"
echo
printf '| Result | Check | Expected | Observed |\n|---|---|---|---|\n'

try signed-chainguard "$CHAINGUARD"
check "Signed Chainguard image (digest)" "admitted, no warning" "$result, $([ "$warned" = no ] && echo 'no warning' || echo warning)"

try signed-release "$RELEASE"
check "Signed production-debug release (digest)" "admitted, no warning" "$result, $([ "$warned" = no ] && echo 'no warning' || echo warning)"

try tagged "$TAGGED"
resolved="$(cat "$OUT/tagged.out" 2>/dev/null || true)"
check "Tag resolved to a verified digest" "digest" "$(case "$resolved" in *@sha256:*) echo digest ;; *) echo "tag kept" ;; esac)" "$resolved"

try unsigned "$UNSIGNED"
if [ "$mode" = warn ]; then
    check "Unsigned image" "admitted with warning" "$result$([ "$warned" = yes ] && echo ' with warning')" "$(reason unsigned)"
else
    check "Unsigned image" "rejected" "$result" "$(reason unsigned)"
fi

kubectl apply -f - >/dev/null <<YAML
apiVersion: policy.sigstore.dev/v1beta1
kind: ClusterImagePolicy
metadata:
  name: drill-wrong-signer
spec:
  mode: enforce
  images:
    - glob: "ghcr.io/fluxcd/source-controller**"
  authorities:
    - keyless:
        url: https://fulcio.sigstore.dev
        identities:
          - issuer: https://token.actions.githubusercontent.com
            subject: https://github.com/chainguard-images/images/.github/workflows/release.yaml@refs/heads/main
      ctlog:
        url: https://rekor.sigstore.dev
YAML
# Wait until the controller has compiled the new policy into its config.
for _ in $(seq 1 30); do
    kubectl -n cosign-system get configmap config-image-policies -o jsonpath='{.data}' | grep -q drill-wrong-signer && break
    sleep 1
done
try wrong-signer "$WRONG_SIGNER"
check "Signed, but by the wrong identity (enforce)" "rejected" "$result" "$(reason wrong-signer)"
kubectl delete clusterimagepolicy drill-wrong-signer >/dev/null

echo
if [ "$failed" -eq 0 ]; then
    echo "VERIFIED: only images with a trusted signature pass cleanly (mode: $mode)."
else
    echo "NOT VERIFIED: at least one check failed. Details:"
    tail -n 3 "$OUT"/*.err
fi
exit "$failed"
