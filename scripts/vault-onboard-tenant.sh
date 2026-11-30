#!/usr/bin/env bash
# vault-onboard-tenant.sh: give a tenant its Vault role and policy (ADR-010).
#
#   scripts/vault-onboard-tenant.sh <namespace>
#
# Run by a Vault administrator, with their own token already in the
# environment (vault login, or VAULT_TOKEN). The token is never printed.
# Needs the tenant's request to have "vault: true", so that
# scripts/onboard-tenant.py generated vault/policies/tenant-<namespace>.hcl.
#
# Writes, idempotently:
#   policy  tenant-<namespace>                   from the generated .hcl
#   role    auth/kubernetes/role/tenant-<namespace>
#           bound to service account <namespace>/app only, 15 min tokens
#   secret  secret/tenants/<namespace>/smoke-test  a non-sensitive marker the
#           tenant smoke test reads (only if it does not exist yet)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
NS="${1:-}"
[[ "$NS" =~ ^app-[a-z0-9-]+$ ]] || { echo "usage: $0 app-<tenant>" >&2; exit 2; }
POLICY_FILE="$ROOT/vault/policies/tenant-$NS.hcl"
[ -r "$POLICY_FILE" ] || { echo "no $POLICY_FILE: does the request say vault: true?" >&2; exit 2; }
command -v vault >/dev/null || { echo "vault CLI is required" >&2; exit 2; }
export VAULT_ADDR="${VAULT_ADDR:-https://vault.kif.io:8200}"
vault token lookup >/dev/null 2>&1 || { echo "no valid Vault token: run 'vault login' first" >&2; exit 2; }

vault policy write "tenant-$NS" "$POLICY_FILE"
vault write "auth/kubernetes/role/tenant-$NS" \
    bound_service_account_names=app \
    bound_service_account_namespaces="$NS" \
    policies="tenant-$NS" \
    ttl=15m \
    max_ttl=1h >/dev/null
echo "role auth/kubernetes/role/tenant-$NS: bound to $NS/app, policy tenant-$NS"

if vault kv get -mount=secret "tenants/$NS/smoke-test" >/dev/null 2>&1; then
    echo "secret/tenants/$NS/smoke-test already exists; left unchanged"
else
    vault kv put -mount=secret "tenants/$NS/smoke-test" marker="onboarded" >/dev/null
    echo "wrote secret/tenants/$NS/smoke-test (non-sensitive marker)"
fi
