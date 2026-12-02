#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

usage() {
    cat <<USAGE
Usage: $(basename "$0") --context <cluster>

Read-only Longhorn health check. Prints one line per check and exits:
  0  every check is green
  1  at least one check is red
  2  usage error or the cluster could not be read

Checks: attached volumes healthy, no faulted volumes, Longhorn nodes Ready and
Schedulable, disks Ready and Schedulable, engine images deployed and compatible,
and the backup target available when one is configured.
Engine image versions in use are printed for context and never turn the result red.
USAGE
    exit 2
}

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
case "${1:-}" in -h|--help) usage ;; esac
require_context

RED=0

read_json() {
    local resource="$1"
    if ! kubectl --context "$CONTEXT" -n longhorn-system get "$resource" -o json 2>/dev/null; then
        echo "ERROR could not read $resource from context $CONTEXT" >&2
        exit 2
    fi
}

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

echo "context: $CONTEXT  namespace: longhorn-system"

volumes_json=$(read_json volumes.longhorn.io)
volumes=$(printf '%s' "$volumes_json" | jq -r '
    .items[]
    | select(.status.robustness == "faulted" or (.status.state == "attached" and .status.robustness != "healthy"))
    | "\(.metadata.name) pvc=\(.status.kubernetesStatus.namespace // "-")/\(.status.kubernetesStatus.pvcName // "-") state=\(.status.state) robustness=\(.status.robustness) replicas=\(.spec.numberOfReplicas)"')
report volumes "$volumes"

nodes_json=$(read_json nodes.longhorn.io)
nodes=$(printf '%s' "$nodes_json" | jq -r '
    .items[]
    | .metadata.name as $node
    | [.status.conditions[]? | select((.type == "Ready" or .type == "Schedulable") and .status != "True") | "\(.type)=\(.status) \(.message // "")"]
    | select(length > 0)
    | "\($node) \(join("; "))"')
report nodes "$nodes"

disks=$(printf '%s' "$nodes_json" | jq -r '
    .items[]
    | .metadata.name as $node
    | (.status.diskStatus // {}) | to_entries[]
    | .key as $disk
    | [.value.conditions[]? | select(.status != "True") | "\(.type)=\(.status) \(.message // "")"]
    | select(length > 0)
    | "\($node)/\($disk) \(join("; "))"')
report disks "$disks"

engineimages=$(read_json engineimages.longhorn.io | jq -r '
    .items[]
    | select(.status.state != "deployed" or .status.incompatible == true)
    | "\(.spec.image) state=\(.status.state) incompatible=\(.status.incompatible)"')
report engineimages "$engineimages"

backuptarget=$(read_json backuptargets.longhorn.io | jq -r '
    .items[]
    | select((.spec.backupTargetURL // "") != "" and .status.available != true)
    | "\(.metadata.name) \(.spec.backupTargetURL) unavailable: \([.status.conditions[]? | .message] | join("; "))"')
report backuptarget "$backuptarget"

echo
echo "engine images in use (context only):"
default_image=$(kubectl --context "$CONTEXT" -n longhorn-system get settings.longhorn.io default-engine-image -o jsonpath='{.value}' 2>/dev/null || true)
printf '%s' "$volumes_json" | jq -r --arg default "$default_image" '
    [.items[] | .status.currentImage // .spec.image] | group_by(.) | .[]
    | "        \(length) volumes on \(.[0])\(if .[0] == $default then " (default)" else "" end)"'

echo
if [[ "$RED" -gt 0 ]]; then
    echo "RESULT: RED ($RED checks)"
    exit 1
fi
echo "RESULT: GREEN"
