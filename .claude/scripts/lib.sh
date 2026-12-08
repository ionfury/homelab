CONTEXT=""
ARGS=()
PORT_FORWARD_PID=""
PORT_FORWARD_LOG=""
PORT_FORWARD_PORT=""
PORT_FORWARD_PIDS=()
PORT_FORWARD_LOGS=()

take_context_flag() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --context)
                CONTEXT="${2:-}"
                shift
                [[ $# -gt 0 ]] && shift
                ;;
            --context=*) CONTEXT="${1#--context=}"; shift ;;
            *) ARGS+=("$1"); shift ;;
        esac
    done
}

require_context() {
    if [[ -z "$CONTEXT" ]]; then
        echo "Error: pass --context <cluster>. The default kubectl context is live, so these scripts never rely on it." >&2
        exit 2
    fi
}

stop_port_forward() {
    local pid log
    for pid in ${PORT_FORWARD_PIDS[@]+"${PORT_FORWARD_PIDS[@]}"}; do
        kill "$pid" 2>/dev/null || true
    done
    for log in ${PORT_FORWARD_LOGS[@]+"${PORT_FORWARD_LOGS[@]}"}; do
        rm -f "$log"
    done
    PORT_FORWARD_PIDS=()
    PORT_FORWARD_LOGS=()
}

start_port_forward() {
    local namespace="$1" target="$2" remote_port="$3"
    require_context
    PORT_FORWARD_LOG=$(mktemp)
    kubectl --context "$CONTEXT" -n "$namespace" port-forward "$target" ":$remote_port" >"$PORT_FORWARD_LOG" 2>&1 &
    PORT_FORWARD_PID=$!
    disown "$PORT_FORWARD_PID"
    PORT_FORWARD_PIDS+=("$PORT_FORWARD_PID")
    PORT_FORWARD_LOGS+=("$PORT_FORWARD_LOG")
    trap stop_port_forward EXIT
    local _
    for _ in $(seq 1 100); do
        PORT_FORWARD_PORT=$(sed -n 's/^Forwarding from 127\.0\.0\.1:\([0-9][0-9]*\).*/\1/p' "$PORT_FORWARD_LOG" | head -1 || true)
        if [[ -n "$PORT_FORWARD_PORT" ]]; then
            return 0
        fi
        if ! kill -0 "$PORT_FORWARD_PID" 2>/dev/null; then
            break
        fi
        sleep 0.1
    done
    echo "Error: port-forward to $namespace/$target on context $CONTEXT failed:" >&2
    cat "$PORT_FORWARD_LOG" >&2
    exit 2
}
