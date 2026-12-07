#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}

SINCE=""
SNAPSHOT=""
BASELINE=""
PROBE=0
ALSO=()
APPS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --since) SINCE="${2:-}"; shift; [[ $# -gt 0 ]] && shift ;;
        --since=*) SINCE="${1#--since=}"; shift ;;
        --snapshot) SNAPSHOT="${2:-}"; shift; [[ $# -gt 0 ]] && shift ;;
        --snapshot=*) SNAPSHOT="${1#--snapshot=}"; shift ;;
        --baseline) BASELINE="${2:-}"; shift; [[ $# -gt 0 ]] && shift ;;
        --baseline=*) BASELINE="${1#--baseline=}"; shift ;;
        --probe) PROBE=1; shift ;;
        --also) ALSO+=("${2:-}"); shift; [[ $# -gt 0 ]] && shift ;;
        --also=*) ALSO+=("${1#--also=}"); shift ;;
        -h|--help) APPS=(); break ;;
        *) APPS+=("$1"); shift ;;
    esac
done

if [[ ${#APPS[@]} -eq 0 ]]; then
    echo "Usage: $(basename "$0") --context <cluster> [--since <RFC3339>] [--probe] [--also <ns>/<resource>/<name>]... [--snapshot <file> | --baseline <file>] <app>..." >&2
    echo "Read-only. After an app-folder migration merges, checks that each app's Kustomization owns apps/<app>," >&2
    echo "its HelmRelease is Ready, owned by that Kustomization and free of the legacy valuesFrom, its pods are Ready" >&2
    echo "and its canary (if any) passes." >&2
    echo "  --since      also fail on a Helm upgrade, a pod start or a Warning event (other than Cilium PacketDrop) in the namespace after that time" >&2
    echo "  --probe      also fail unless every TCP port on the app's LoadBalancer services accepts a connection from here" >&2
    echo "  --snapshot   before the merge: record UIDs of the namespace, PVCs, PV bindings, services, LB IPs, pods," >&2
    echo "               restart counts and the Helm revision to <file>, then exit" >&2
    echo "  --baseline   after the merge: fail on any difference from that snapshot" >&2
    echo "  --also       an object outside the app's namespace that the app folder owns; its UID and generation join the" >&2
    echo "               snapshot. A CNPG Cluster also adds its instance PVCs and pods and must be healthy, fully ready," >&2
    echo "               continuously archiving and have its last backup succeeded" >&2
    echo "Exits 0 when all are green, 1 when any is red, 2 on usage or read errors." >&2
    exit 2
fi
if [[ -n "$SNAPSHOT" && -n "$BASELINE" ]]; then
    echo "Error: --snapshot and --baseline are exclusive" >&2
    exit 2
fi
if [[ -n "$BASELINE" && ! -r "$BASELINE" ]]; then
    echo "Error: cannot read baseline $BASELINE" >&2
    exit 2
fi
require_context

read_json() {
    local out
    if ! out=$(kubectl --context "$CONTEXT" "$@" -o json 2>&1); then
        echo "ERROR kubectl $*: $out" >&2
        exit 2
    fi
    printf '%s' "$out"
}

identity() {
    local namespace="$1" revision="$2" ns pvcs services pods
    ns=$(read_json get namespace "$namespace")
    pvcs=$(read_json -n "$namespace" get pvc)
    services=$(read_json -n "$namespace" get svc)
    pods=$(read_json -n "$namespace" get pods)
    jq -cn --argjson ns "$ns" --argjson pvcs "$pvcs" --argjson services "$services" --argjson pods "$pods" --arg rev "$revision" '{
        namespace: $ns.metadata.uid,
        helm_revision: $rev,
        pvcs: ($pvcs.items | map({key: .metadata.name, value: {uid: .metadata.uid, pv: .spec.volumeName}}) | from_entries),
        services: ($services.items | map({key: .metadata.name, value: {uid: .metadata.uid, lb: ([.status.loadBalancer.ingress[]?.ip] | join(","))}}) | from_entries),
        pods: ($pods.items | map(select(.status.phase != "Succeeded")) | map({key: .metadata.name, value: {uid: .metadata.uid, restarts: ([.status.containerStatuses[]?.restartCount] | add // 0)}}) | from_entries)
    }'
}

is_cnpg_cluster() {
    jq -e '.kind == "Cluster" and (.apiVersion | startswith("postgresql.cnpg.io/"))' >/dev/null <<<"$1"
}

also_identity() {
    local spec="$1" ns resource name obj extra="{}" pvcs pods
    IFS=/ read -r ns resource name <<<"$spec"
    obj=$(read_json -n "$ns" get "$resource" "$name")
    if is_cnpg_cluster "$obj"; then
        pvcs=$(read_json -n "$ns" get pvc -l "cnpg.io/cluster=$name")
        pods=$(read_json -n "$ns" get pods -l "cnpg.io/cluster=$name")
        extra=$(jq -cn --argjson pvcs "$pvcs" --argjson pods "$pods" '{
            pvcs: ($pvcs.items | map({key: .metadata.name, value: {uid: .metadata.uid, pv: .spec.volumeName}}) | from_entries),
            pods: ($pods.items | map(select(.status.phase != "Succeeded")) | map({key: .metadata.name, value: {uid: .metadata.uid, restarts: ([.status.containerStatuses[]?.restartCount] | add // 0)}}) | from_entries)
        }')
    fi
    jq -cn --argjson o "$obj" --argjson extra "$extra" '{uid: $o.metadata.uid, generation: $o.metadata.generation} + $extra'
}

cnpg_health() {
    jq -r '[
        (if .status.phase != "Cluster in healthy state" then "phase \(.status.phase)" else empty end),
        (if (.status.readyInstances // 0) != .spec.instances then "ready instances \(.status.readyInstances // 0)/\(.spec.instances)" else empty end),
        (.status.conditions[]? | select(.type == "Ready" or .type == "ContinuousArchiving" or .type == "LastBackupSucceeded") | select(.status != "True") | "\(.type)=\(.status)")
    ] | .[]' <<<"$1"
}

identity_diff() {
    jq -rn --argjson a "$1" --argjson b "$2" '
        ([$a | paths(scalars)] | map(. as $p | select(($a | getpath($p)) != ($b | getpath($p))) | "\(map(tostring) | join(".")): \($a | getpath($p)) -> \($b | getpath($p) // "missing")"))
        + ([$b | paths(scalars)] | map(. as $p | select(($a | getpath($p)) == null) | "\(map(tostring) | join(".")): new \($b | getpath($p))"))
        | .[]'
}

probe_load_balancers() {
    local namespace="$1" name ip port
    read_json -n "$namespace" get svc | jq -r '.items[] | select(.spec.type == "LoadBalancer") | .metadata.name as $n
        | (.status.loadBalancer.ingress[]?.ip) as $ip | .spec.ports[] | select(.protocol == "TCP") | "\($n) \($ip) \(.port)"' |
    while read -r name ip port; do
        if nc -z -w 3 "$ip" "$port" >/dev/null 2>&1; then
            echo "open $name $ip:$port/TCP"
        else
            echo "closed $name $ip:$port/TCP"
        fi
    done
}

kustomizations=$(read_json -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io)
helmreleases=$(read_json -n flux-system get helmreleases.helm.toolkit.fluxcd.io)
canaries=$(read_json get canary -A)

if [[ -n "$SNAPSHOT" ]]; then
    snapshot="{}"
    for app in "${APPS[@]}"; do
        hr=$(printf '%s' "$helmreleases" | jq -c --arg n "$app" '.items[] | select(.metadata.name == $n)')
        if [[ -z "$hr" ]]; then
            echo "Error: HelmRelease flux-system/$app not found" >&2
            exit 2
        fi
        namespace=$(printf '%s' "$hr" | jq -r '.spec.targetNamespace')
        revision=$(printf '%s' "$hr" | jq -r '.status.history[0].version // "?"')
        current=$(identity "$namespace" "$revision")
        snapshot=$(jq -c --arg app "$app" --argjson id "$current" '. + {($app): $id}' <<<"$snapshot")
        printf '%s' "$current" | jq -r --arg app "$app" '"\($app): namespace \(.namespace), helm revision \(.helm_revision), \(.pvcs | length) PVCs, \(.services | length) services, \(.pods | length) pods"'
    done
    for spec in ${ALSO[@]+"${ALSO[@]}"}; do
        current=$(also_identity "$spec")
        snapshot=$(jq -c --arg spec "$spec" --argjson id "$current" '._also += {($spec): $id}' <<<"$snapshot")
        printf '%s' "$current" | jq -r --arg spec "$spec" '"also \($spec): generation \(.generation)\(if .pvcs then ", \(.pvcs | length) PVCs, \(.pods | length) pods" else "" end)"'
    done
    jq . <<<"$snapshot" > "$SNAPSHOT"
    echo "snapshot written to $SNAPSHOT"
    exit 0
fi

red=0
for app in "${APPS[@]}"; do
    reasons=()

    ks=$(printf '%s' "$kustomizations" | jq -c --arg n "$app" '.items[] | select(.metadata.name == $n)')
    if [[ -z "$ks" ]]; then
        reasons+=("Kustomization flux-system/$app not found")
    else
        path=$(printf '%s' "$ks" | jq -r '.spec.path')
        [[ "$path" == "kubernetes/clusters/$CONTEXT/apps/$app" ]] || reasons+=("Kustomization path is $path, not apps/$app")
        ready=$(printf '%s' "$ks" | jq -r '[.status.conditions[]? | select(.type == "Ready")][0].status // "Unknown"')
        [[ "$ready" == "True" ]] || reasons+=("Kustomization Ready=$ready")
    fi

    hr=$(printf '%s' "$helmreleases" | jq -c --arg n "$app" '.items[] | select(.metadata.name == $n)')
    namespace=""
    if [[ -z "$hr" ]]; then
        reasons+=("HelmRelease flux-system/$app not found")
    else
        namespace=$(printf '%s' "$hr" | jq -r '.spec.targetNamespace')
        ready=$(printf '%s' "$hr" | jq -r '[.status.conditions[]? | select(.type == "Ready")][0].status // "Unknown"')
        [[ "$ready" == "True" ]] || reasons+=("HelmRelease Ready=$ready")
        owner=$(printf '%s' "$hr" | jq -r '.metadata.labels["kustomize.toolkit.fluxcd.io/name"] // "none"')
        [[ "$owner" == "$app" ]] || reasons+=("HelmRelease owned by Kustomization $owner, not $app")
        stale=$(printf '%s' "$hr" | jq -r '[.spec.valuesFrom[]?.name] | join(",")')
        [[ -z "$stale" ]] || reasons+=("HelmRelease still has valuesFrom $stale")
        revision=$(printf '%s' "$hr" | jq -r '.status.history[0].version // "?"')
        deployed=$(printf '%s' "$hr" | jq -r '.status.history[0].lastDeployed // .status.history[0].firstDeployed // ""')
        echo "$app: helm revision $revision, last deployed ${deployed:-unknown}"
        if [[ -n "$SINCE" && -n "$deployed" && "$deployed" > "$SINCE" ]]; then
            reasons+=("Helm upgraded at $deployed, after $SINCE")
        fi
    fi

    if [[ -n "$namespace" ]]; then
        pods=$(read_json -n "$namespace" get pods)
        not_ready=$(printf '%s' "$pods" | jq -r '[.items[] | select(.status.phase != "Succeeded") | select(([.status.conditions[]? | select(.type == "Ready")][0].status // "False") != "True") | .metadata.name] | join(",")')
        [[ -z "$not_ready" ]] || reasons+=("pods not Ready: $not_ready")
        if [[ -n "$SINCE" ]]; then
            started=$(printf '%s' "$pods" | jq -r --arg s "$SINCE" '[.items[] | select(.status.phase != "Succeeded") | select((.status.startTime // "") > $s or ([.status.containerStatuses[]?.state.running.startedAt // ""] | any(. > $s))) | .metadata.name] | join(",")')
            [[ -z "$started" ]] || reasons+=("pods (re)started after $SINCE: $started")
        fi
    fi

    canary=$(printf '%s' "$canaries" | jq -r --arg exact "http-check-$app" '[.items[] | select(.metadata.name == $exact)][0] // empty | .status.status // "unknown"')
    if [[ -n "$canary" && "$canary" != "Passed" && "$canary" != "Healthy" ]]; then
        reasons+=("canary http-check-$app status $canary")
    fi

    if [[ -n "$SINCE" && -n "$namespace" ]]; then
        warnings=$(read_json -n "$namespace" get events | jq -r --arg s "$SINCE" '[.items[]
            | select(.type == "Warning" and .reason != "PacketDrop")
            | select((.lastTimestamp // .eventTime // .metadata.creationTimestamp // "") > $s)
            | "\(.reason) \(.involvedObject.kind)/\(.involvedObject.name): \(.message | .[0:120])"] | unique | .[]')
        while read -r line; do
            [[ -n "$line" ]] && reasons+=("Warning event after $SINCE: $line")
        done <<<"$warnings"
    fi

    if [[ $PROBE -eq 1 && -n "$namespace" ]]; then
        probes=$(probe_load_balancers "$namespace")
        if [[ -n "$probes" ]]; then
            printf '%s\n' "$probes" | sed "s/^/$app: probe /"
        fi
        while read -r line; do
            [[ -n "$line" ]] && reasons+=("LoadBalancer port $line")
        done < <(printf '%s\n' "$probes" | grep '^closed' || true)
    fi

    if [[ -n "$BASELINE" && -n "$namespace" ]]; then
        before=$(jq -c --arg app "$app" '.[$app] // empty' "$BASELINE")
        if [[ -z "$before" ]]; then
            reasons+=("no baseline for $app in $BASELINE")
        else
            current=$(identity "$namespace" "$revision")
            while read -r line; do
                [[ -n "$line" ]] && reasons+=("changed since baseline: $line")
            done < <(identity_diff "$before" "$current")
            [[ -n "$(identity_diff "$before" "$current")" ]] || echo "$app: namespace, PVCs, PV bindings, services, LB IPs, pods, restarts and helm revision match the baseline"
        fi
    fi

    if [[ ${#reasons[@]} -eq 0 ]]; then
        echo "GREEN $app"
    else
        red=1
        echo "RED $app"
        printf '  %s\n' "${reasons[@]}"
    fi
done

for spec in ${ALSO[@]+"${ALSO[@]}"}; do
    reasons=()
    IFS=/ read -r also_ns also_resource also_name <<<"$spec"
    obj=$(read_json -n "$also_ns" get "$also_resource" "$also_name")
    if is_cnpg_cluster "$obj"; then
        while read -r line; do
            [[ -n "$line" ]] && reasons+=("CNPG $line")
        done < <(cnpg_health "$obj")
        jq -r --arg spec "$spec" '"also \($spec): \(.status.phase), \(.status.readyInstances // 0)/\(.spec.instances) ready, last backup \(.status.lastSuccessfulBackup // "none")"' <<<"$obj"
    fi
    if [[ -n "$BASELINE" ]]; then
        before=$(jq -c --arg spec "$spec" '._also[$spec] // empty' "$BASELINE")
        if [[ -z "$before" ]]; then
            reasons+=("no baseline for $spec in $BASELINE")
        else
            diff=$(identity_diff "$before" "$(also_identity "$spec")")
            while read -r line; do
                [[ -n "$line" ]] && reasons+=("changed since baseline: $line")
            done <<<"$diff"
            [[ -n "$diff" ]] || echo "also $spec: UID, generation$(is_cnpg_cluster "$obj" && echo ", instance PVCs, PV bindings, pods and restarts") match the baseline"
        fi
    fi
    if [[ ${#reasons[@]} -eq 0 ]]; then
        echo "GREEN also $spec"
    else
        red=1
        echo "RED also $spec"
        printf '  %s\n' "${reasons[@]}"
    fi
done

echo
if [[ $red -eq 0 ]]; then
    echo "RESULT: GREEN"
    exit 0
fi
echo "RESULT: RED"
exit 1
