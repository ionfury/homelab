#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/../../scripts/lib.sh"

usage() {
    cat <<EOF
Usage: $(basename "$0") --context <cluster> [--keep] <dashboard.json> <out.png>

Renders an unmerged dashboard on the cluster's Grafana: pushes a copy with uid wip-<uid>,
renders it to PNG through the image renderer over the dashboard's own time range, and deletes
the copy on exit. With --keep the copy stays at /d/wip-<uid> for the owner to open, until it is
deleted or Grafana restarts (it has no persistence). The copy never replaces the real dashboard.
EOF
    exit 2
}

KEEP=false
take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
if [[ "${1:-}" == "--keep" ]]; then
    KEEP=true
    shift
fi
[[ $# -eq 2 ]] || usage
DASHBOARD="$1"
OUT="$2"

start_port_forward monitoring svc/grafana 80
GRAFANA="http://127.0.0.1:$PORT_FORWARD_PORT"

read -r UID_WIP HEIGHT FROM < <(python3 - "$DASHBOARD" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
bottom = max(p["gridPos"]["y"] + p["gridPos"]["h"] for p in d["panels"])
print(f"wip-{d['uid']}"[:40], bottom * 38 + 140, d["time"]["from"])
PY
)

cleanup() {
    if [[ "$KEEP" == "false" ]]; then
        curl -s -o /dev/null -X DELETE "$GRAFANA/api/dashboards/uid/$UID_WIP" || true
    fi
    stop_port_forward
}
trap cleanup EXIT

python3 - "$DASHBOARD" "$UID_WIP" <<'PY' > "$OUT.payload.json"
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
d["uid"] = sys.argv[2]
d["title"] = "[WIP] " + d["title"]
d["refresh"] = ""
print(json.dumps({"dashboard": d, "overwrite": True, "message": "dashboarding preview"}))
PY

curl -sf -X POST -H "Content-Type: application/json" --data-binary "@$OUT.payload.json" "$GRAFANA/api/dashboards/db" >/dev/null || {
    echo "Error: Grafana refused the dashboard" >&2
    curl -s -X POST -H "Content-Type: application/json" --data-binary "@$OUT.payload.json" "$GRAFANA/api/dashboards/db" >&2
    rm -f "$OUT.payload.json"
    exit 1
}
rm -f "$OUT.payload.json"

curl -sf -o "$OUT" "$GRAFANA/render/d/$UID_WIP/wip?orgId=1&from=$FROM&to=now&width=1600&height=$HEIGHT&kiosk=true&timeout=90&theme=dark" || {
    echo "Error: render failed" >&2
    exit 1
}
echo "$OUT"
