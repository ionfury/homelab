#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
if [[ $# -lt 1 || "$1" == "-h" || "$1" == "--help" ]]; then
    echo "Usage: $(basename "$0") --context <cluster> <namespace> [since]" >&2
    echo "Read-only. Port-forwards hubble-relay unless HUBBLE_SERVER is set." >&2
    echo "Exits 0 when no flows were dropped in the window and no PacketDrop events exist, 1 otherwise, 2 on usage or read errors." >&2
    exit 2
fi
require_context
NS="$1"
SINCE="${2:-5m}"

if [[ -z "${HUBBLE_SERVER:-}" ]]; then
    start_port_forward kube-system svc/hubble-relay 80
    HUBBLE_SERVER="127.0.0.1:$PORT_FORWARD_PORT"
fi
export HUBBLE_SERVER

observe() {
    hubble observe --server "$HUBBLE_SERVER" "$@"
}

if ! dropped_json=$(observe --verdict DROPPED --namespace "$NS" --since "$SINCE" -o json 2>&1); then
    echo "ERROR $dropped_json" >&2
    exit 2
fi
dropped_count=$(printf '%s\n' "$dropped_json" | grep -c . || true)

echo "=== DROPPED flows in $NS (last $SINCE), grouped ==="
printf '%s\n' "$dropped_json" | jq -r 'select(.flow != null) | .flow | [
    (.source.namespace // "?") + "/" + (.source.pod_name // (.source.labels // [] | join(","))),
    "->",
    (.destination.namespace // "?") + "/" + (.destination.pod_name // (.destination.labels // [] | join(","))),
    "port:", (.l4.TCP.destination_port // .l4.UDP.destination_port // "?" | tostring),
    (.drop_reason_desc // "")
  ] | join(" ")' 2>/dev/null | sort | uniq -c | sort -rn || true

echo
echo "=== DNS egress (UDP 53) ==="
observe --from-namespace "$NS" --protocol UDP --port 53 --since "$SINCE" | tail -5 || true
echo
echo "=== Database egress (TCP 5432) ==="
observe --from-namespace "$NS" --to-namespace database --port 5432 --since "$SINCE" | tail -5 || true
echo
echo "=== Internet egress (TCP 443) ==="
observe --from-namespace "$NS" --to-identity world --port 443 --since "$SINCE" | tail -5 || true
echo
echo "=== Ingress from istio-gateway ==="
observe --from-namespace istio-gateway --to-namespace "$NS" --since "$SINCE" | tail -5 || true
echo
echo "=== Prometheus scrape from monitoring ==="
observe --from-namespace monitoring --to-namespace "$NS" --since "$SINCE" | tail -5 || true
echo
echo "=== CiliumNetworkPolicies in $NS and profile CCNPs ==="
kubectl --context "$CONTEXT" get cnp -n "$NS" 2>/dev/null || echo "(no CNPs)"
kubectl --context "$CONTEXT" get ccnp 2>/dev/null | grep -E 'NAME|baseline|profile' || echo "(no matching CCNPs)"
echo
echo "=== Namespace labels ==="
kubectl --context "$CONTEXT" get namespace "$NS" -o jsonpath='{.metadata.labels}' | jq .

echo
echo "=== PacketDrop events in $NS (kept longer than the Hubble flow buffer) ==="
drop_events=$(kubectl --context "$CONTEXT" get events -n "$NS" --field-selector reason=PacketDrop \
    -o jsonpath='{range .items[*]}{.lastTimestamp}{" "}{.involvedObject.name}{" "}{.message}{"\n"}{end}' 2>/dev/null || true)
event_count=$(printf '%s' "$drop_events" | grep -c . || true)
if [[ "$event_count" -gt 0 ]]; then
    printf '%s\n' "$drop_events" | sort | tail -n 10
else
    echo "(none)"
fi

echo
if [[ "$dropped_count" -eq 0 && "$event_count" -eq 0 ]]; then
    echo "RESULT: GREEN (no dropped flows in $SINCE and no PacketDrop events)"
    exit 0
fi
echo "RESULT: RED ($dropped_count dropped flows in $SINCE, $event_count PacketDrop events)"
exit 1
