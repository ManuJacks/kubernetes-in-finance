#!/usr/bin/env bash
# Smoke test of the reference ledger image (CHG-2026-12-05-reference-ledger),
# run as the Kubernetes manifest runs it: read-only root, no capabilities,
# non-root, 64 MiB limit, data on a volume.
#
#   scripts/ledger-smoke.sh [image]   (default: builds kif-ledger:ci)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${1:-}"
NAME="kif-ledger-smoke-$$"
VOLUME="kif-ledger-data-$$"
PORT=18080

if [[ -z "$IMAGE" ]]; then
  IMAGE=kif-ledger:ci
  docker build -q -t "$IMAGE" "$ROOT/workloads/ledger" >/dev/null
fi

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker volume rm "$VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker volume create "$VOLUME" >/dev/null
docker run --rm --user 0 --entrypoint chown -v "$VOLUME:/data" "$IMAGE" 65532:65532 /data
docker run -d --name "$NAME" --read-only --cap-drop ALL --security-opt no-new-privileges \
  -m 64m -v "$VOLUME:/data" -e LEDGER_SEED_ACCOUNTS=acc-a:1000,acc-b:0 \
  -p "127.0.0.1:$PORT:8080" "$IMAGE" >/dev/null

for _ in $(seq 100); do
  curl -sf "localhost:$PORT/healthz" >/dev/null && break
  sleep 0.1
done

fail() { echo "FAIL: $*" >&2; docker logs "$NAME" >&2 || true; exit 1; }
post() { curl -s -o /tmp/ledger-smoke.$$ -w '%{http_code}' -H "Idempotency-Key: $1" -d "$2" "localhost:$PORT/transfers"; }

body='{"from":"acc-a","to":"acc-b","amount_minor":250}'
[[ "$(post smoke-0001 "$body")" == 201 ]] || fail "first transfer is not 201"
first="$(cat /tmp/ledger-smoke.$$)"
[[ "$(post smoke-0001 "$body")" == 200 ]] || fail "replay is not 200"
[[ "$(cat /tmp/ledger-smoke.$$)" == "$first" ]] || fail "replay returned a different transfer"
[[ "$(post smoke-0001 '{"from":"acc-a","to":"acc-b","amount_minor":9}')" == 409 ]] || fail "reused key with a new body is not 409"
rm -f /tmp/ledger-smoke.$$

totals="$(curl -sf "localhost:$PORT/totals")"
[[ "$totals" == '{"accounts":2,"total_minor":1000,"transfers":1}' ]] || fail "totals: $totals"
curl -sf "localhost:$PORT/audit/verify" | grep -q '"valid":true' || fail "audit chain"

# Restart on the same volume: the transfer and the chain survive.
docker restart "$NAME" >/dev/null
for _ in $(seq 100); do
  curl -sf "localhost:$PORT/healthz" >/dev/null && break
  sleep 0.1
done
[[ "$(curl -sf "localhost:$PORT/totals")" == "$totals" ]] || fail "data lost across a restart"
curl -sf "localhost:$PORT/audit/verify" | grep -q '"entries":3' || fail "audit entries after restart"

echo "ok: transfer, replay, conflict, totals, audit chain, restart ($(docker stats --no-stream --format '{{.MemUsage}}' "$NAME"))"
