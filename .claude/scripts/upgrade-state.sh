#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

usage() {
    cat <<USAGE
Usage: $(basename "$0") --context <cluster>

Read-only check of node upgrade state before a Talos, Kubernetes or Longhorn
change is merged. Prints one line per check and exits:
  0  no tuppr upgrade is running or failed, and every node runs the same
     Talos and kubelet version as its upgrade target
  1  an upgrade is running or failed, or nodes are on mixed or off-target versions
  2  usage error or the cluster could not be read

Phases come from tuppr's JobPhase (api/v1alpha1/shared_types.go). Pending and
MaintenanceWindow mean a target is set and waiting for its window; they stay
green but are printed, because merging another bump replaces that target.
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
    if ! kubectl --context "$CONTEXT" get "$resource" -o json 2>/dev/null; then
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

echo "context: $CONTEXT"

talos_json=$(read_json talosupgrades.tuppr.home-operations.com)
kube_json=$(read_json kubernetesupgrades.tuppr.home-operations.com)
nodes_json=$(read_json nodes)

upgrades=$(jq -n --argjson t "$talos_json" --argjson k "$kube_json" '
    [($t.items[] | {kind: "TalosUpgrade", name: .metadata.name, target: .spec.talos.version, status: (.status // {})}),
     ($k.items[] | {kind: "KubernetesUpgrade", name: .metadata.name, target: .spec.kubernetes.version, status: (.status // {})})]')

echo
echo "tuppr:"
printf '%s' "$upgrades" | jq -r '.[]
    | "        \(.kind)/\(.name) target=\(.target) phase=\(.status.phase // "-") next_window=\(.status.nextMaintenanceWindow // "-") message=\(.status.message // "-")"'
echo

running=$(printf '%s' "$upgrades" | jq -r '.[]
    | select(.status.phase as $p | ["HealthChecking","PreHook","Draining","Upgrading","Rebooting","PostHook"] | index($p))
    | "\(.kind)/\(.name) phase=\(.status.phase) node=\(.status.currentNode // .status.controllerNode // "-")"')
report "no upgrade running" "$running"

failed=$(printf '%s' "$upgrades" | jq -r '.[]
    | select(.status.phase == "Failed" or ((.status.failedNodes // []) | length) > 0 or ((.status.lastError // "") != ""))
    | "\(.kind)/\(.name) phase=\(.status.phase // "-") failed_nodes=\((.status.failedNodes // []) | map(if type == "object" then (.nodeName // tostring) else . end) | join(",")) error=\(.status.lastError // "-")"')
report "no upgrade failed" "$failed"

talos_target=$(printf '%s' "$talos_json" | jq -r '.items[0].spec.talos.version // ""')
kube_target=$(printf '%s' "$kube_json" | jq -r '.items[0].spec.kubernetes.version // ""')

echo
echo "nodes:"
printf '%s' "$nodes_json" | jq -r '.items[]
    | "        \(.metadata.name) os=\(.status.nodeInfo.osImage) kubelet=\(.status.nodeInfo.kubeletVersion) kernel=\(.status.nodeInfo.kernelVersion) unschedulable=\(.spec.unschedulable // false)"'
echo

mixed=$(printf '%s' "$nodes_json" | jq -r '
    ([.items[].status.nodeInfo.osImage] | unique) as $os
    | ([.items[].status.nodeInfo.kubeletVersion] | unique) as $kubelet
    | (if ($os | length) > 1 then "talos versions: \($os | join(", "))" else empty end),
      (if ($kubelet | length) > 1 then "kubelet versions: \($kubelet | join(", "))" else empty end)')
report "nodes on one version" "$mixed"

off_target=$(printf '%s' "$nodes_json" | jq -r --arg talos "$talos_target" --arg kube "$kube_target" '.items[]
    | select(($talos != "" and (.status.nodeInfo.osImage | contains("(" + $talos + ")") | not))
          or ($kube != "" and .status.nodeInfo.kubeletVersion != $kube))
    | "\(.metadata.name) os=\(.status.nodeInfo.osImage) kubelet=\(.status.nodeInfo.kubeletVersion) targets talos=\($talos) kubernetes=\($kube)"')
report "nodes on tuppr target" "$off_target"

cordoned=$(printf '%s' "$nodes_json" | jq -r '.items[] | select(.spec.unschedulable == true) | .metadata.name')
report "no node cordoned" "$cordoned"

echo
if [[ "$RED" -gt 0 ]]; then
    echo "RESULT: RED ($RED checks)"
    exit 1
fi
echo "RESULT: GREEN"
