#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

usage() {
    cat <<EOF
Usage: $(basename "$0") --context <cluster> <dashboard.json>

Runs every query in a Grafana dashboard JSON against the cluster: Prometheus targets
against Prometheus, Loki and Tempo targets over the last 24h against Loki and Tempo.
Red when a query errors, names a metric Prometheus has not seen in 24h (even behind
"or vector(0)"), or the dashboard breaks
a house rule (id not null, datasource uid not prometheus, loki or tempo, an unescaped \${ that Flux
rewrites). An empty result whose metrics exist, or a Loki or Tempo query that matches nothing, is
reported but stays green; the condition may simply be absent.

Exit 0 green, 1 red, 2 could not reach the cluster.

Environment:
  PROMETHEUS_URL  Use this URL instead of opening a port-forward with --context
  LOKI_URL        Likewise for Loki, needed only when a panel queries Loki
  TEMPO_URL       Likewise for Tempo, needed only when a panel queries Tempo
EOF
    exit 2
}

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
[[ $# -eq 1 ]] || usage
[[ -f "$1" ]] || { echo "Error: $1 not found" >&2; exit 2; }

if [[ -z "${PROMETHEUS_URL:-}" ]]; then
    start_port_forward monitoring svc/prometheus-operated 9090
    PROMETHEUS_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi
if [[ -z "${LOKI_URL:-}" ]] && grep -q '"type": "loki"' "$1"; then
    start_port_forward monitoring svc/loki-headless 3100
    LOKI_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

if [[ -z "${TEMPO_URL:-}" ]] && grep -q '"type": "tempo"' "$1"; then
    start_port_forward monitoring svc/tempo 3200
    TEMPO_URL="http://127.0.0.1:$PORT_FORWARD_PORT"
fi

VERSIONS_ENV="$(dirname "$0")/../../kubernetes/platform/versions.env" PROMETHEUS_URL="$PROMETHEUS_URL" LOKI_URL="${LOKI_URL:-}" TEMPO_URL="${TEMPO_URL:-}" python3 - "$1" <<'PY'
import json, os, re, sys, time, urllib.parse, urllib.request

base = os.environ["PROMETHEUS_URL"]
loki = os.environ["LOKI_URL"]
tempo = os.environ["TEMPO_URL"]

def tempo_matches(target):
    now = int(time.time())
    if target.get("metricsQueryType"):
        path, params = "/api/metrics/query", {"q": target["query"], "start": now - 86400, "end": now}
    else:
        path, params = "/api/search", {"q": target["query"], "start": now - 86400, "end": now, "limit": target.get("limit", 20), "spss": 1}
    try:
        with urllib.request.urlopen(f"{tempo}{path}?" + urllib.parse.urlencode(params), timeout=120) as response:
            body = json.load(response)
    except urllib.error.HTTPError as err:
        return 0, err.read().decode(errors="replace").strip()
    except OSError as err:
        print(f"Error: Tempo unreachable: {err}", file=sys.stderr)
        sys.exit(2)
    return len(body.get("series", body.get("traces", []))), None

def loki_lines(expr):
    now = int(time.time())
    params = {"query": expr, "start": f"{now - 86400}000000000", "end": f"{now}000000000", "limit": 1000}
    url = f"{loki}/loki/api/v1/query_range?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return sum(len(s["values"]) for s in json.load(response)["data"]["result"]), None
    except urllib.error.HTTPError as err:
        return 0, err.read().decode(errors="replace").strip()
    except OSError as err:
        print(f"Error: Loki unreachable: {err}", file=sys.stderr)
        sys.exit(2)
path = sys.argv[1]
text = open(path, encoding="utf-8").read()
dash = json.loads(text)
red = []

def api(endpoint, params):
    url = f"{base}/api/v1/{endpoint}?" + urllib.parse.urlencode(params, doseq=True)
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        return json.load(err)
    except OSError as err:
        print(f"Error: Prometheus unreachable: {err}", file=sys.stderr)
        sys.exit(2)

KEYWORDS = {"by", "without", "on", "ignoring", "group_left", "group_right", "and", "or", "unless",
            "bool", "offset", "inf", "nan", "time", "vector", "scalar"}

def metric_names(expr):
    stripped = re.sub(r'"(?:[^"\\]|\\.)*"', "", expr)
    stripped = re.sub(r"\{[^}]*\}", "", stripped)
    stripped = re.sub(r"\[[^\]]*\]", "", stripped)
    stripped = re.sub(r"\b(by|without|on|ignoring|group_left|group_right)\s*\([^)]*\)", "", stripped)
    names = set()
    for match in re.finditer(r"[A-Za-z_:][A-Za-z0-9_:]*", stripped):
        rest = stripped[match.end():].lstrip()
        word = match.group(0)
        if rest.startswith("(") or word.lower() in KEYWORDS or re.fullmatch(r"\d+[smhdwy]", word):
            continue
        names.add(word)
    return names

def resolve(expr, constants):
    expr = expr.replace("$__rate_interval", "5m").replace("$__interval", "5m").replace("$__range", "1h")
    for name, value in constants.items():
        expr = expr.replace(f"${name}", value)
    return expr

if dash.get("id") is not None:
    red.append('dashboard "id" must be null')
pairs = (line.split("=", 1) for line in open(os.environ["VERSIONS_ENV"], encoding="utf-8") if "=" in line and not line.startswith("#"))
versions = {k.strip(): v.strip() for k, v in pairs}
raw = {v["name"]: str(v.get("query", "")) for v in dash.get("templating", {}).get("list", []) if v.get("type") in ("constant", "textbox")}
scrubbed = text
for value in raw.values():
    scrubbed = scrubbed.replace(json.dumps(value)[1:-1], "")
if "${" in scrubbed:
    red.append("contains '${' outside a constant value, which Flux postBuild substitution rewrites")
constants = {}
for name, value in raw.items():
    missing = [m for m in re.findall(r"\$\{(\w+)\}", value) if m not in versions]
    if missing:
        red.append(f"constant {name} uses ${{{missing[0]}}}, which is not in kubernetes/platform/versions.env")
    constants[name] = re.sub(r"\$\{(\w+)\}", lambda m: versions.get(m.group(1), ""), value)
constants.update({v["name"]: v.get("allValue") or ".*" for v in dash.get("templating", {}).get("list", []) if v.get("type") == "query"})
constants = dict(sorted(constants.items(), key=lambda kv: -len(kv[0])))
known = {}
checked = 0
for panel in dash.get("panels", []):
    title = panel.get("title") or f"panel {panel.get('id')}"
    for target in panel.get("targets", []):
        uid = (target.get("datasource") or panel.get("datasource") or {}).get("uid")
        if uid == "loki":
            checked += 1
            lines, error = loki_lines(resolve(target.get("expr", ""), constants))
            label = f"{title} {target.get('refId')}"
            if error:
                red.append(f"{label}: {error}")
            elif lines:
                print(f"ok     {label}: {lines} log lines in 24h")
            else:
                print(f"empty  {label}: no log lines in 24h")
            continue
        if uid == "tempo":
            checked += 1
            label = f"{title} {target.get('refId')}"
            matches, error = tempo_matches({**target, "query": resolve(target.get("query", ""), constants)})
            if error:
                red.append(f"{label}: {error}")
            elif matches:
                print(f"ok     {label}: {matches} {'series' if target.get('metricsQueryType') else 'traces'} in 24h")
            else:
                print(f"empty  {label}: nothing matched in 24h")
            continue
        if uid in ("cloudwatch", "__expr__"):
            print(f"skip   {title} {target.get('refId')}: {uid} queries are not checked")
            continue
        if uid != "prometheus":
            red.append(f"{title} {target.get('refId')}: datasource uid {uid!r}, want 'prometheus', 'loki' or 'tempo'")
            continue
        expr = resolve(target.get("expr", ""), constants)
        checked += 1
        result = api("query", {"query": expr})
        label = f"{title} {target.get('refId')}"
        if result.get("status") != "success":
            red.append(f"{label}: {result.get('error')}")
            continue
        series = result["data"]["result"]
        missing = []
        for name in sorted(metric_names(expr)):
            if name not in known:
                found = api("series", {"match[]": name, "start": "-86400"})
                known[name] = bool(found.get("data"))
            if not known[name]:
                missing.append(name)
        if missing:
            red.append(f"{label}: Prometheus has no series for {', '.join(missing)}")
        elif series:
            print(f"ok     {label}: {len(series)} series")
        else:
            print(f"empty  {label}: no series now; its metrics exist")

for line in red:
    print(f"RED    {line}")
print(f"{checked} queries checked, {len(red)} red")
sys.exit(1 if red else 0)
PY
