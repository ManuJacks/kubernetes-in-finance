# Vault smoke test after the 2026-12-01 seal

Run by the platform owner on 2026-12-05, about 21:37 UTC. Vault had been
sealed from the 2026-12-01 host reset
([INC-2026-12-01](../../incidents/INC-2026-12-01-host-memory-exhaustion.md))
until the owner unsealed it around 12:57 UTC. The test runs as
`debug-system/prod-debug-sa`.

```text
$ scripts/vault-kubernetes-smoke-test.sh
Creating temporary CA ConfigMap and smoke-test pod...
authenticated=true lease_duration=900 policies=["default","production-debug-secrets"]
application_path_http_status=200
database_path_http_status=403
Vault Kubernetes smoke test passed; temporary resources will be removed.
```

The output holds no token, JWT or secret value.

Result: after the unseal, Kubernetes login works, tokens last 15 minutes, the
application path is allowed (`200`) and the database path is denied (`403`).
This repeats the checks in the
[2026-11-26 evidence](2026-11-26-vault-kubernetes-auth.md) §1.
