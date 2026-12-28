#!/usr/bin/env bash
# End-to-end alert delivery check: inject a synthetic alert into Alertmanager,
# then confirm ntfy received it on that severity's topic and not on the other
# one. Proves routing, the webhooks and the topics work; does not exercise
# Prometheus rule evaluation (promtool tests do).
#
# Usage: scripts/alerting/verify-delivery.sh [page|ticket]
# The synthetic alert expires after 2 minutes; ntfy sends a "resolved"
# notification when it does.

set -euo pipefail

severity="${1:-ticket}"
[[ "$severity" == page || "$severity" == ticket ]] || { echo "usage: $0 [page|ticket]" >&2; exit 2; }
secrets="${MONITORING_HOME:-$HOME/.local/share/kubernetes-in-finance/monitoring}/secrets"
am="${ALERTMANAGER_URL:-http://127.0.0.1:9093}"
[[ "$severity" == page ]] && other=ticket || other=page
# The URLs Alertmanager itself uses, without the query. Never printed.
topic_url() { sed 's/?.*//' "$secrets/ntfy-$1-url"; }
own_url="$(topic_url "$severity")"
other_url="$(topic_url "$other")"
[[ "$own_url" != "$other_url" ]] || { echo "pages and tickets share one ntfy topic; run 13-monitoring.yml" >&2; exit 1; }
marker="delivery-check-$(date +%s)"
now=$(date -u +%Y-%m-%dT%H:%M:%SZ)
ends=$(date -u -d '+2 minutes' +%Y-%m-%dT%H:%M:%SZ)
since=$(date +%s)

# True when this severity's synthetic alert is among the given messages. The severity
# is matched too: a "resolved" message of an earlier check may still arrive.
received() { grep 'AlertDeliveryCheck' <<<"$1" | grep "Severity: $severity" >/dev/null; }
messages() { curl -fsS "$1/json?poll=1&since=$since"; }

curl -fsS -X POST "$am/api/v2/alerts" -H 'Content-Type: application/json' -d "[{
  \"labels\": {\"alertname\": \"AlertDeliveryCheck\", \"severity\": \"$severity\", \"check\": \"$marker\"},
  \"annotations\": {\"summary\": \"Synthetic alert: delivery check ($severity). No action needed.\", \"runbook\": \"docs/monitoring/README.md\"},
  \"startsAt\": \"$now\", \"endsAt\": \"$ends\"}]" >/dev/null

# group_wait is 30 s; allow up to 90 s for delivery.
for _ in $(seq 1 18); do
  sleep 5
  own="$(messages "$own_url")" || continue
  if received "$own"; then
    elsewhere="$(messages "$other_url")" || { echo "delivered, but the $other topic could not be read to rule out misrouting" >&2; exit 1; }
    if received "$elsewhere"; then
      echo "MISROUTED: the $severity also reached the $other topic" >&2
      exit 1
    fi
    echo "delivered: AlertDeliveryCheck severity=$severity reached the $severity topic, and not the $other topic, in about $(( $(date +%s) - since )) s"
    exit 0
  fi
done
echo "NOT delivered within 90 s; check Alertmanager logs and alertmanager_notifications_failed_total" >&2
exit 1
