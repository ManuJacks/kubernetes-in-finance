#!/usr/bin/env bash
# render-policy-controller.sh: render the sigstore policy-controller chart into
# kubernetes/supply-chain/policy-controller.yaml (ADR-012). Run after changing
# the values or the chart version; CI does not have helm, so the rendered file
# is committed and reviewed.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHART_VERSION=0.10.8
helm repo add sigstore https://sigstore.github.io/helm-charts >/dev/null 2>&1 || true
helm repo update sigstore >/dev/null
{
    echo "# Rendered by scripts/render-policy-controller.sh from sigstore/policy-controller"
    echo "# chart ${CHART_VERSION}. Do not edit; change policy-controller-values.yaml."
    helm template policy-controller sigstore/policy-controller --version "$CHART_VERSION" \
        --namespace cosign-system --no-hooks \
        -f "$ROOT/kubernetes/supply-chain/policy-controller-values.yaml"
} > "$ROOT/kubernetes/supply-chain/policy-controller.yaml"
echo "wrote kubernetes/supply-chain/policy-controller.yaml"
