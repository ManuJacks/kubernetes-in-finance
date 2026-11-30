#!/usr/bin/env bash
# verify-images.sh: the CI gate for images (ADR-012).
#
#   scripts/supply-chain/verify-images.sh [images.txt]
#
# For every image in the list: it must be pinned by digest, its Sigstore
# signature must match the expected signer (the same identities the cluster's
# ClusterImagePolicies trust), and unless it carries a dated exemption it must
# have no fixed HIGH or CRITICAL vulnerabilities. Needs docker.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
LIST="${1:-$ROOT/scripts/supply-chain/images.txt}"
COSIGN="ghcr.io/sigstore/cosign/cosign:v2.6.1@sha256:68839b7f13dac5a6744a5d8818e984dd39183374e37855c19e14d623d9bc9037"
TRIVY="ghcr.io/aquasecurity/trivy:0.68.1@sha256:a93fd67162843c0f749002af9245fe9a2e5edc41445bd71d3949c803e95ef05b"
ISSUER="https://token.actions.githubusercontent.com"

identity_args() {
    case "$1" in
        chainguard)
            echo "--certificate-identity=https://github.com/chainguard-images/images/.github/workflows/release.yaml@refs/heads/main" ;;
        manujacks-release)
            echo "--certificate-identity-regexp=^https://github\.com/ManuJacks/(production-debug|kubernetes-in-finance)/\.github/workflows/publish-container\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$" ;;
        *) echo "unknown signer: $1" >&2; return 1 ;;
    esac
}

failed=0
printf '| Image | Signature | Scan (fixed HIGH/CRITICAL) |\n|---|---|---|\n'
while read -r image signer scan; do
    case "$image" in ''|'#'*) continue ;; esac
    [[ "$image" == *@sha256:* ]] || { printf '| %s | FAIL: not pinned by digest | - |\n' "$image"; failed=1; continue; }

    if docker run --rm "$COSIGN" verify "$image" \
         --certificate-oidc-issuer="$ISSUER" "$(identity_args "$signer")" >/dev/null 2>&1; then
        sig="PASS ($signer)"
    else
        sig="FAIL (no valid $signer signature)"; failed=1
    fi

    case "$scan" in
        required)
            count="$(docker run --rm -v trivy-cache:/root/.cache "$TRIVY" image --quiet --scanners vuln \
                       --severity HIGH,CRITICAL --ignore-unfixed --format json "$image" \
                     | python3 -c 'import sys,json;d=json.load(sys.stdin);print(sum(len(r.get("Vulnerabilities") or []) for r in d.get("Results",[])))')"
            if [ "$count" -eq 0 ]; then result="PASS (0)"; else result="FAIL ($count)"; failed=1; fi ;;
        exempt-until=*)
            result="EXEMPT until ${scan#exempt-until=}" ;;
        *)
            result="FAIL (unknown scan value $scan)"; failed=1 ;;
    esac
    printf '| %s | %s | %s |\n' "$image" "$sig" "$result"
done < "$LIST"
exit "$failed"
