#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
if [[ $# -ne 1 || "$1" == "-h" || "$1" == "--help" ]]; then
    echo "Usage: $(basename "$0") --context <cluster> <app-name>" >&2
    echo "Read-only. Finds http-check-<app> (or a canary whose name contains <app>)." >&2
    echo "Exits 0 when it passed, 1 when it failed or does not exist, 2 on usage or read errors." >&2
    exit 2
fi
require_context
APP="$1"

if ! canaries=$(kubectl --context "$CONTEXT" get canary -A -o json 2>&1); then
    echo "ERROR $canaries" >&2
    exit 2
fi

canary=$(printf '%s' "$canaries" | jq -c --arg exact "http-check-$APP" --arg app "$APP" '
    ([.items[] | select(.metadata.name == $exact)] + [.items[] | select(.metadata.name | contains($app))])[0] // empty')

if [[ -z "$canary" ]]; then
    echo "No canary named http-check-$APP or containing $APP. Existing canaries:"
    printf '%s' "$canaries" | jq -r '.items[] | "  \(.metadata.namespace)/\(.metadata.name)"'
    echo
    echo "RESULT: RED (no canary)"
    exit 1
fi

printf '%s' "$canary" | jq -r '
    "canary: \(.metadata.namespace)/\(.metadata.name)",
    "status: \(.status.status // "unknown")",
    "message: \(.status.message // "-")",
    "last check: \(.status.lastCheck // "never")",
    "uptime 1h: \(.status.uptime1h // "n/a")",
    (.status.checks // {} | to_entries[] | "check \(.key)")'

status=$(printf '%s' "$canary" | jq -r '.status.status // "unknown"')
echo
case "$status" in
    Passed|Healthy) echo "RESULT: GREEN"; exit 0 ;;
    *) echo "RESULT: RED (status $status)"; exit 1 ;;
esac
