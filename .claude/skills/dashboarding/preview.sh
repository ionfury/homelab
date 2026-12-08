#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/../../scripts/lib.sh"

usage() {
    cat <<EOF
Usage: $(basename "$0") --context <cluster> [--keep] <dashboard.json> <out.png>
       $(basename "$0") --context <cluster> --delete <dashboard.json>

Renders an unmerged dashboard on the cluster's Grafana: pushes a copy with uid wip-<uid>,
renders it to PNG through the image renderer over the dashboard's own time range, and deletes
the copy on exit. With --keep the copy stays at /d/wip-<uid> for the owner to open, until
--delete removes it or Grafana restarts (it has no persistence). The copy never replaces the
real dashboard.
EOF
    exit 2
}

MODE=render
take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
case "${1:-}" in
    --keep) MODE=keep; shift ;;
    --delete) MODE=delete; shift ;;
esac
if [[ "$MODE" == "delete" ]]; then
    [[ $# -eq 1 ]] || usage
else
    [[ $# -eq 2 ]] || usage
fi
DASHBOARD="$1"
OUT="${2:-}"

read -r UID_WIP HEIGHT FROM < <(python3 - "$DASHBOARD" <<'PY'
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
bottom = max(p["gridPos"]["y"] + p["gridPos"]["h"] for p in d["panels"])
print(f"wip-{d['uid']}"[:40], bottom * 38 + 140, d["time"]["from"])
PY
)

start_port_forward monitoring svc/grafana 80
GRAFANA="http://127.0.0.1:$PORT_FORWARD_PORT"

delete_wip() {
    curl -s -o /dev/null -X DELETE "$GRAFANA/api/dashboards/uid/$UID_WIP" || true
}

if [[ "$MODE" == "delete" ]]; then
    delete_wip
    status=$(curl -s -o /dev/null -w "%{http_code}" "$GRAFANA/api/dashboards/uid/$UID_WIP")
    [[ "$status" == "404" ]] || { echo "Error: $UID_WIP still answers $status" >&2; exit 1; }
    echo "deleted $UID_WIP"
    exit 0
fi

cleanup() {
    [[ "$MODE" == "keep" ]] || delete_wip
    stop_port_forward
}
trap cleanup EXIT

VERSIONS_ENV="$(dirname "$0")/../../../kubernetes/platform/versions.env" python3 - "$DASHBOARD" "$UID_WIP" <<'PY' > "$OUT.payload.json"
import json, os, re, sys
pairs = (line.split("=", 1) for line in open(os.environ["VERSIONS_ENV"], encoding="utf-8") if "=" in line and not line.startswith("#"))
versions = {k.strip(): v.strip() for k, v in pairs}
text = re.sub(r"\$\{(\w+)\}", lambda m: versions.get(m.group(1), m.group(0)), open(sys.argv[1], encoding="utf-8").read())
d = json.loads(text)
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
[[ "$MODE" == "keep" ]] && echo "kept at /d/$UID_WIP"
exit 0
