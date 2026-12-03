#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
case "${1:-}" in
    -h|--help)
        echo "Usage: $(basename "$0") --context <cluster> [external|internal]" >&2
        echo "Read-only. Exits 0 when the gateway certificate is Ready and unexpired, 1 when not, 2 on usage or read errors." >&2
        exit 2
        ;;
esac
require_context
GATEWAY="${1:-external}"

if ! cert_json=$(kubectl --context "$CONTEXT" get certificate "$GATEWAY" -n istio-gateway -o json 2>&1); then
    echo "ERROR $cert_json" >&2
    exit 2
fi

echo "=== Certificates in istio-gateway ==="
kubectl --context "$CONTEXT" get certificates -n istio-gateway
echo
echo "=== Certificate $GATEWAY conditions ==="
printf '%s' "$cert_json" | jq -r '.status.conditions[]? | "\(.type)=\(.status) \(.reason // "") \(.message // "")"'
printf '%s' "$cert_json" | jq -r '"notAfter=\(.status.notAfter // "unknown") renewalTime=\(.status.renewalTime // "unknown")"'
echo
echo "=== ClusterIssuers ==="
kubectl --context "$CONTEXT" get clusterissuers
echo
echo "=== CertificateRequests in istio-gateway ==="
kubectl --context "$CONTEXT" get certificaterequests -n istio-gateway
echo
echo "=== Served certificate in secret ${GATEWAY}-tls ==="
kubectl --context "$CONTEXT" get secret "${GATEWAY}-tls" -n istio-gateway -o jsonpath='{.data.tls\.crt}' \
    | base64 -d | openssl x509 -noout -subject -issuer -dates -ext subjectAltName 2>/dev/null || echo "(could not decode ${GATEWAY}-tls)"

if [[ "$GATEWAY" == "external" ]]; then
    echo
    echo "=== SNI routing through the external gateway ==="
    gateway_ip=$(kubectl --context "$CONTEXT" get gateway external -n istio-gateway \
        -o jsonpath='{.metadata.annotations.lbipam\.cilium\.io/ips}' 2>/dev/null || true)
    domain=$(kubectl --context "$CONTEXT" get cm -n flux-system cluster-vars \
        -o jsonpath='{.data.external_domain}' 2>/dev/null || true)
    if [[ -n "$gateway_ip" && -n "$domain" ]]; then
        echo "gateway $gateway_ip, domain $domain"
        curl -ksI --max-time 5 --resolve "test.$domain:443:$gateway_ip" "https://test.$domain/" | head -1 \
            || echo "connection failed (expected when nothing routes test.$domain)"
    else
        echo "could not read the gateway IP or external_domain"
    fi
fi

ready=$(printf '%s' "$cert_json" | jq -r '[.status.conditions[]? | select(.type == "Ready")][0].status // "Unknown"')
expired=$(printf '%s' "$cert_json" | jq -r '(.status.notAfter // "") as $t | if $t == "" then "unknown" elif ($t | fromdateiso8601) < now then "yes" else "no" end')
echo
if [[ "$ready" == "True" && "$expired" == "no" ]]; then
    echo "RESULT: GREEN"
    exit 0
fi
echo "RESULT: RED (Ready=$ready expired=$expired)"
exit 1
