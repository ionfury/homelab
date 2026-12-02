#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}

JOB_NAME="${1:-}"

if [[ -z "$JOB_NAME" ]]; then
    echo "Usage: $(basename "$0") --context <cluster> <job-name>" >&2
    echo "Read-only. Exits 0 when every matching scrape target is up, 1 when none match or one is down, 2 on usage errors." >&2
    exit 2
fi

PROMETHEUS_URL="${PROMETHEUS_URL:-}"
if [[ -z "$PROMETHEUS_URL" ]]; then
    start_port_forward monitoring svc/prometheus-operated 9090
    PROMETHEUS_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

echo "=== ServiceMonitor Check: $JOB_NAME ==="
echo "Using Prometheus at: $PROMETHEUS_URL"
echo ""

if ! curl -sf "$PROMETHEUS_URL/-/ready" >/dev/null 2>&1; then
    echo "ERROR: Prometheus not accessible at $PROMETHEUS_URL" >&2
    exit 2
fi

echo "=== Searching for job '$JOB_NAME' in active targets ==="
TARGETS=$(curl -sf "$PROMETHEUS_URL/api/v1/targets" 2>/dev/null || echo '{"data":{"activeTargets":[]}}')

MATCHES=$(echo "$TARGETS" | jq -r --arg job "$JOB_NAME" \
    '[.data.activeTargets[] | select(.labels.job | ascii_downcase | contains($job | ascii_downcase))]')

MATCH_COUNT=$(echo "$MATCHES" | jq 'length')

if [[ "$MATCH_COUNT" -eq 0 ]]; then
    echo "No targets found matching job '$JOB_NAME'"
    echo ""
    echo "=== Available jobs ==="
    echo "$TARGETS" | jq -r '.data.activeTargets[].labels.job' | sort -u | head -30 || true
    echo ""
    echo "Possible reasons:"
    echo "  1. ServiceMonitor not created (check helm values serviceMonitor.enabled)"
    echo "  2. ServiceMonitor labels don't match Prometheus selector"
    echo "  3. Target namespace not being scraped"
    echo "  4. Prometheus hasn't reloaded yet (wait 30-60s)"
    exit 1
fi

echo "Found $MATCH_COUNT target(s):"
echo ""

echo "$MATCHES" | jq -r '.[] | "Job: \(.labels.job)\n  Instance: \(.labels.instance)\n  State: \(.health)\n  Last Scrape: \(.lastScrape)\n  Scrape Duration: \(.lastScrapeDuration)s\n"'

UNHEALTHY=$(echo "$MATCHES" | jq '[.[] | select(.health != "up")] | length')
if [[ "$UNHEALTHY" -gt 0 ]]; then
    echo "WARNING: $UNHEALTHY target(s) not healthy"
    echo ""
    echo "Unhealthy targets:"
    echo "$MATCHES" | jq -r '.[] | select(.health != "up") | "  \(.labels.instance): \(.lastError)"'
    exit 1
fi

echo "=== All targets healthy ==="
exit 0
