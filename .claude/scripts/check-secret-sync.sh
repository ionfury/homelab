#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
if [[ $# -ne 2 ]]; then
    echo "Usage: $(basename "$0") --context <cluster> <externalsecret-name> <namespace>" >&2
    echo "Read-only. Exits 0 when the ExternalSecret is Ready, 1 when it is not, 2 on usage or read errors." >&2
    exit 2
fi
require_context
NAME="$1"
NAMESPACE="$2"

if ! es_json=$(kubectl --context "$CONTEXT" get externalsecret "$NAME" -n "$NAMESPACE" -o json 2>&1); then
    echo "ERROR $es_json" >&2
    exit 2
fi

echo "=== ExternalSecret $NAMESPACE/$NAME ==="
kubectl --context "$CONTEXT" get externalsecret "$NAME" -n "$NAMESPACE" -o wide
echo
echo "=== Conditions ==="
printf '%s' "$es_json" | jq -r '.status.conditions[]? | "\(.type)=\(.status) \(.reason // "") \(.message // "")"'
echo
echo "=== ClusterSecretStore ==="
kubectl --context "$CONTEXT" get clustersecretstore aws-ssm
echo
echo "=== External Secrets operator logs mentioning $NAME (last 50 lines) ==="
kubectl --context "$CONTEXT" logs -n external-secrets -l app.kubernetes.io/name=external-secrets --tail=500 2>/dev/null \
    | grep -F "$NAME" | tail -n 50 || echo "(no matching log lines)"

ready=$(printf '%s' "$es_json" | jq -r '[.status.conditions[]? | select(.type == "Ready")][0].status // "Unknown"')
echo
if [[ "$ready" == "True" ]]; then
    echo "RESULT: GREEN"
    exit 0
fi
echo "RESULT: RED (Ready=$ready)"
exit 1
