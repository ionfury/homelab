#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/../../scripts/lib.sh"

usage() {
    cat <<EOF
Usage: $(basename "$0") --context <cluster> <out.html> <spec.yaml> [spec.yaml...]

Renders one or more dashboard specs as a single HTML mock, one tab per spec, with every
panel filled from the cluster's Prometheus, Loki and Tempo. Publish the HTML as an artifact for review.
EOF
    exit 2
}

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
[[ $# -ge 2 ]] || usage

if [[ -z "${PROMETHEUS_URL:-}" ]]; then
    start_port_forward monitoring svc/prometheus-operated 9090
    PROMETHEUS_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

if [[ -z "${LOKI_URL:-}" ]]; then
    start_port_forward monitoring svc/loki-headless 3100
    LOKI_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

if [[ -z "${TEMPO_URL:-}" ]] && grep -q 'datasource: tempo' "${@:2}"; then
    start_port_forward monitoring svc/tempo 3200
    TEMPO_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

PROMETHEUS_URL="$PROMETHEUS_URL" LOKI_URL="$LOKI_URL" TEMPO_URL="${TEMPO_URL:-}" python3 "$(dirname "$0")/mock.py" "$@"
