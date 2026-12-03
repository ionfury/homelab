#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
if [[ $# -ne 2 ]]; then
    echo "Usage: $(basename "$0") --context <cluster> <namespace> <app-name>" >&2
    echo "Read-only. Exits 0 when every pod of the app is running and ready, 1 when not, 2 on usage or read errors." >&2
    exit 2
fi
require_context
NAMESPACE="$1"
APP="$2"

pods='{"items":[]}'
for selector in "app.kubernetes.io/name=$APP" "app=$APP"; do
    if ! pods=$(kubectl --context "$CONTEXT" get pods -n "$NAMESPACE" -l "$selector" -o json 2>&1); then
        echo "ERROR $pods" >&2
        exit 2
    fi
    if [[ $(printf '%s' "$pods" | jq '.items | length') -gt 0 ]]; then
        break
    fi
done

count=$(printf '%s' "$pods" | jq '.items | length')
echo "=== Pods for $APP in $NAMESPACE ($count) ==="
if [[ "$count" -eq 0 ]]; then
    echo "no pods match app.kubernetes.io/name=$APP or app=$APP"
    echo
    echo "RESULT: RED (no pods)"
    exit 1
fi

printf '%s' "$pods" | jq -r '.items[] | {
    name: .metadata.name,
    phase: .status.phase,
    ready: ([(.status.containerStatuses // [])[] | .ready] | all),
    waiting: ([(.status.initContainerStatuses // [])[], (.status.containerStatuses // [])[] | .state.waiting.reason // empty] | unique | join(",")),
    lastexit: ([(.status.containerStatuses // [])[] | .lastState.terminated | select(. != null) | "\(.reason) exit=\(.exitCode)"] | unique | join(",")),
    restarts: ([(.status.containerStatuses // [])[] | .restartCount] | add // 0),
    images: ([.spec.containers[] | .image] | join(","))
  } | "\(.name) phase=\(.phase) ready=\(.ready) waiting=\(.waiting) last-exit=\(.lastexit) restarts=\(.restarts) images=\(.images)"'

unhealthy=$(printf '%s' "$pods" | jq '[.items[]
    | select(.status.phase != "Running"
        or ([(.status.containerStatuses // [])[] | .ready] | all | not)
        or ([(.status.containerStatuses // [])[] | .state.waiting.reason // empty] | length > 0))] | length')

echo
echo "=== Recent events in $NAMESPACE mentioning $APP ==="
kubectl --context "$CONTEXT" get events -n "$NAMESPACE" --sort-by=.lastTimestamp 2>/dev/null | grep -F "$APP" | tail -n 10 || echo "(none)"

echo
if [[ "$unhealthy" -eq 0 ]]; then
    echo "RESULT: GREEN"
    exit 0
fi
echo "RESULT: RED ($unhealthy of $count pods unhealthy)"
exit 1
