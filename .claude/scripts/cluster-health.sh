#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

usage() {
    cat <<USAGE
Usage: $(basename "$0") --context <cluster> [namespace]

Read-only health sweep. Prints one line per check and exits:
  0  every check is green
  1  at least one check is red
  2  usage error or the cluster could not be read

Checks: nodes Ready, pods running and ready, HelmReleases and Kustomizations
Ready, PVCs Bound, unsilenced firing alerts (Watchdog and InfoInhibitor ignored).
With a namespace, Flux objects match by namespace, targetNamespace or name, because
HelmReleases live in flux-system.
Recent warning events are printed for context and never turn the result red.
USAGE
    exit 2
}

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
case "${1:-}" in -h|--help) usage ;; esac
require_context
NAMESPACE="${1:-}"

RED=0

read_json() {
    local what="$1"
    shift
    if ! kubectl --context "$CONTEXT" "$@" -o json 2>/dev/null; then
        echo "ERROR could not read $what from context $CONTEXT" >&2
        exit 2
    fi
}

SCOPE=(-A)
if [[ -n "$NAMESPACE" ]]; then
    SCOPE=(-n "$NAMESPACE")
fi

report() {
    local check="$1" findings="$2"
    if [[ -z "$findings" ]]; then
        printf 'GREEN %s\n' "$check"
    else
        RED=$((RED + 1))
        printf 'RED   %s\n' "$check"
        printf '%s\n' "$findings" | sed 's/^/        /'
    fi
}

echo "context: $CONTEXT  scope: ${NAMESPACE:-all namespaces}"

nodes=$(read_json nodes get nodes | jq -r '
    .items[]
    | select([.status.conditions[]? | select(.type == "Ready" and .status == "True")] | length == 0)
    | "\(.metadata.name) NotReady"')
report nodes "$nodes"

pods=$(read_json pods get pods "${SCOPE[@]}" | jq -r '
    .items[]
    | select(.status.phase != "Succeeded")
    | {
        id: "\(.metadata.namespace)/\(.metadata.name)",
        phase: .status.phase,
        waiting: ([(.status.initContainerStatuses // [])[], (.status.containerStatuses // [])[] | .state.waiting.reason // empty] | unique),
        notready: ([(.status.containerStatuses // [])[] | select(.ready != true) | .name]),
        restarts: ([(.status.containerStatuses // [])[] | .restartCount] | add // 0),
        lastexit: ([(.status.containerStatuses // [])[] | .lastState.terminated.reason // empty] | unique)
      }
    | select(.phase != "Running" or (.waiting | length) > 0 or (.notready | length) > 0)
    | "\(.id) phase=\(.phase) waiting=\(.waiting | join(",")) notready=\(.notready | join(",")) restarts=\(.restarts) last-exit=\(.lastexit | join(","))"')
report pods "$pods"

flux_not_ready='
    .items[]
    | select($ns == "" or .metadata.namespace == $ns or .spec.targetNamespace == $ns or .metadata.name == $ns)
    | ([.status.conditions[]? | select(.type == "Ready")][0]) as $ready
    | select(.spec.suspend == true or $ready == null or $ready.status != "True")
    | "\(.metadata.namespace)/\(.metadata.name) \(if .spec.suspend == true then "suspended" else ($ready.reason // "NoStatus") end): \(($ready.message // "") | gsub("\n"; " ") | .[0:200])"'

helmreleases=$(read_json helmreleases get helmreleases.helm.toolkit.fluxcd.io -A | jq -r --arg ns "$NAMESPACE" "$flux_not_ready")
report helmreleases "$helmreleases"

kustomizations=$(read_json kustomizations get kustomizations.kustomize.toolkit.fluxcd.io -A | jq -r --arg ns "$NAMESPACE" "$flux_not_ready")
report kustomizations "$kustomizations"

pvcs=$(read_json pvcs get pvc "${SCOPE[@]}" | jq -r '
    .items[]
    | select(.status.phase != "Bound")
    | "\(.metadata.namespace)/\(.metadata.name) \(.status.phase)"')
report pvcs "$pvcs"

ALERTS_URL='http://localhost:9093/api/v2/alerts?active=true&silenced=false&inhibited=false'
if alerts_json=$(kubectl --context "$CONTEXT" -n monitoring exec alertmanager-kube-prometheus-stack-0 -c alertmanager -- wget -qO- "$ALERTS_URL" 2>/dev/null); then
    alerts=$(printf '%s' "$alerts_json" | jq -r --arg ns "$NAMESPACE" '
        .[]
        | select(.labels.alertname != "Watchdog" and .labels.alertname != "InfoInhibitor")
        | select($ns == "" or .labels.namespace == $ns)
        | "\(.labels.alertname) severity=\(.labels.severity // "none") namespace=\(.labels.namespace // "-") since=\(.startsAt) \(.annotations.summary // "")"')
else
    alerts="could not query Alertmanager in monitoring/alertmanager-kube-prometheus-stack-0"
fi
report alerts "$alerts"

echo
echo "recent warning events (context only):"
kubectl --context "$CONTEXT" get events "${SCOPE[@]}" --field-selector type=Warning --sort-by=.lastTimestamp 2>/dev/null \
    | tail -n 10 | sed 's/^/        /' || true

echo
if [[ "$RED" -gt 0 ]]; then
    echo "RESULT: RED ($RED checks)"
    exit 1
fi
echo "RESULT: GREEN"
