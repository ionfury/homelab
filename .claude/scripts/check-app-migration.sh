#!/bin/bash
set -euo pipefail

source "$(dirname "$0")/lib.sh"

take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}

SINCE=""
APPS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --since) SINCE="${2:-}"; shift; [[ $# -gt 0 ]] && shift ;;
        --since=*) SINCE="${1#--since=}"; shift ;;
        -h|--help) APPS=(); break ;;
        *) APPS+=("$1"); shift ;;
    esac
done

if [[ ${#APPS[@]} -eq 0 ]]; then
    echo "Usage: $(basename "$0") --context <cluster> [--since <RFC3339>] <app>..." >&2
    echo "Read-only. After an app-folder migration merges, checks that each app's Kustomization owns apps/<app>," >&2
    echo "its HelmRelease is Ready, owned by that Kustomization and free of the legacy valuesFrom, its pods are Ready" >&2
    echo "and its canary (if any) passes. With --since, also fails on a Helm upgrade or pod start after that time." >&2
    echo "Exits 0 when all are green, 1 when any is red, 2 on usage or read errors." >&2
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

kustomizations=$(read_json -n flux-system get kustomizations.kustomize.toolkit.fluxcd.io)
helmreleases=$(read_json -n flux-system get helmreleases.helm.toolkit.fluxcd.io)
canaries=$(read_json get canary -A)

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

    if [[ ${#reasons[@]} -eq 0 ]]; then
        echo "GREEN $app"
    else
        red=1
        echo "RED $app"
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
