#!/bin/bash
set -euo pipefail

SCRIPTS="$(cd "$(dirname "$0")" && pwd -P)"
REPO="$(cd "$SCRIPTS/../.." && pwd -P)"
source "$SCRIPTS/lib.sh"

STATE_DIR="${HOMELAB_STATE_DIR:-$HOME/.homelab}/poller"
MIN_AGE_SECONDS="${POLLER_MIN_AGE_SECONDS:-1800}"
DAILY_CAP="${POLLER_DAILY_CAP:-3}"
CLAUDE_MODEL="${POLLER_MODEL:-haiku}"
CLAUDE_MAX_TURNS="${POLLER_MAX_TURNS:-20}"
CLAUDE_MAX_BUDGET_USD="${POLLER_MAX_BUDGET_USD:-1.00}"
KEYCHAIN_SERVICE="${POLLER_KEYCHAIN_SERVICE:-homelab-alert-poller}"
KEYCHAIN_ACCOUNT="${POLLER_KEYCHAIN_ACCOUNT:-discord-webhook}"
MCP_KEYCHAIN_ACCOUNT="${POLLER_MCP_KEYCHAIN_ACCOUNT:-mcp-key}"

usage() {
    cat <<USAGE >&2
Usage: $(basename "$0") --context <cluster> [--dry-run] [--alerts-file <json>] [--now <epoch>]
       $(basename "$0") filter [--now <epoch>] < alertmanager-alerts.json

Reads Alertmanager /api/v2/alerts and acts on alerts that are active, unsilenced,
uninhibited, firing for ${MIN_AGE_SECONDS}s or more, and not Watchdog or InfoInhibitor.
Alerts are grouped by alertname; one group is one incident.

For each group with no open incident file, it creates one through incident.sh,
runs one read-only claude -p diagnosis while fewer than $DAILY_CAP runs happened
today (UTC), appends the result to the incident file and posts a summary to Discord.
A group whose incident is still open is skipped until incident.sh resolves it.

  --dry-run           Print what would happen; no incident files, state, claude or Discord
  --alerts-file FILE  Read alerts from FILE instead of a port-forward to Alertmanager
  --now EPOCH         Evaluate alert age at this time instead of now

The Discord webhook comes from DISCORD_WEBHOOK_URL or the macOS keychain item
service "$KEYCHAIN_SERVICE", account "$KEYCHAIN_ACCOUNT".
The MCP gateway key comes from HOMELAB_MCP_KEY or the keychain item service
"$KEYCHAIN_SERVICE", account "$MCP_KEYCHAIN_ACCOUNT". Without it the diagnosis
runs with the scripts only.
State: $STATE_DIR/runs.log, one "<date> <alertname>" line per claude run.

Exit: 0 the poll completed, 2 usage error or Alertmanager could not be read.
USAGE
    exit 2
}

filter_alerts() {
    local now="$1"
    jq -c --argjson now "$now" --argjson min_age "$MIN_AGE_SECONDS" '
        [ .[]
          | select(.status.state == "active")
          | select((.status.silencedBy // []) | length == 0)
          | select((.status.inhibitedBy // []) | length == 0)
          | select((.status.mutedBy // []) | length == 0)
          | select(.labels.alertname as $name | ["Watchdog", "InfoInhibitor"] | index($name) | not)
          | . + {started: (.startsAt | sub("\\.[0-9]+"; "") | fromdateiso8601)}
          | select($now - .started >= $min_age)
        ]
        | group_by(.labels.alertname)
        | map({
            alertname: .[0].labels.alertname,
            since: (map(.started) | min | todate),
            count: length,
            severity: ([.[].labels.severity // empty] | unique | join(",")),
            summary: ([.[].annotations.summary // .[].annotations.description // empty] | first // ""),
            alerts: map({labels, annotations, startsAt})
          })
        | .[]'
}

fetch_alerts() {
    if [[ -n "$ALERTS_FILE" ]]; then
        cat "$ALERTS_FILE"
        return
    fi
    start_port_forward monitoring svc/alertmanager-operated 9093
    if ! curl -fsS "http://127.0.0.1:$PORT_FORWARD_PORT/api/v2/alerts?active=true" ; then
        echo "Error: could not read Alertmanager on context $CONTEXT" >&2
        exit 2
    fi
}

webhook_url() {
    if [[ -n "${DISCORD_WEBHOOK_URL:-}" ]]; then
        printf '%s' "$DISCORD_WEBHOOK_URL"
        return
    fi
    security find-generic-password -s "$KEYCHAIN_SERVICE" -a "$KEYCHAIN_ACCOUNT" -w 2>/dev/null
}

mcp_key() {
    if [[ -n "${HOMELAB_MCP_KEY:-}" ]]; then
        printf '%s' "$HOMELAB_MCP_KEY"
        return
    fi
    security find-generic-password -s "$KEYCHAIN_SERVICE" -a "$MCP_KEYCHAIN_ACCOUNT" -w 2>/dev/null
}

runs_today() {
    local log="$STATE_DIR/runs.log"
    [[ -f "$log" ]] || { echo 0; return; }
    grep -c "^$(date -u +%Y-%m-%d) " "$log" || true
}

record_run() {
    mkdir -p "$STATE_DIR"
    printf '%s %s\n' "$(date -u +%Y-%m-%d)" "$1" >> "$STATE_DIR/runs.log"
}

diagnose() {
    local group="$1" incident="$2"
    local prompt key access mcp=()
    key=$(mcp_key) || true
    if [[ -n "$key" ]]; then
        mcp=(--mcp-config "$REPO/.claude/poller/mcp.json")
        access="Read cluster objects, pod logs, metrics and Loki with the mcp__homelab__ tools."
    else
        echo "Warning: no MCP gateway key; diagnosing with the scripts only" >&2
        access="The MCP gateway is not configured, so use only the scripts."
    fi
    prompt=$(cat <<PROMPT
The alert $(jq -r .alertname <<<"$group") has been firing on the live cluster since $(jq -r .since <<<"$group").
Alertmanager reports these instances:

$(jq . <<<"$group")

Diagnose it read-only with the troubleshooting skill: steps 1 to 3, then the step 5 report.
You are running unattended. You cannot edit files, open PRs or change the cluster, so stop at a prepared fix
for the owner. $access You have no kubectl; where the skill names a kubectl command, use the matching tool.
Pass --context live to the scripts in .claude/scripts/.
The poller writes your reply to $incident; do not write it yourself.
Start your reply with one line "SUMMARY: " and at most 200 characters naming the likely cause and the next command.
PROMPT
)
    local settings="$REPO/.claude/poller/settings.json" allow=() deny=() rule
    while IFS= read -r rule; do allow+=("$rule"); done < <(jq -r '.permissions.allow[]' "$settings")
    while IFS= read -r rule; do deny+=("$rule"); done < <(jq -r '.permissions.deny[]' "$settings")
    (
        cd "$REPO"
        export HOMELAB_MCP_KEY="$key"
        claude -p "$prompt" \
            --model "$CLAUDE_MODEL" \
            --effort low \
            --max-turns "$CLAUDE_MAX_TURNS" \
            --max-budget-usd "$CLAUDE_MAX_BUDGET_USD" \
            --setting-sources project \
            --permission-mode dontAsk \
            --strict-mcp-config \
            ${mcp[@]+"${mcp[@]}"} \
            --no-session-persistence \
            --output-format text \
            --tools "Bash,Read,Grep,Glob,Skill,WebFetch" \
            --settings "$settings" \
            --allowedTools "${allow[@]}" \
            --disallowedTools "${deny[@]}" \
            < /dev/null
    )
}

post_discord() {
    local url="$1" content="$2"
    jq -cn --arg content "${content:0:1900}" '{content: $content, allowed_mentions: {parse: []}}' \
        | curl -fsS -H 'Content-Type: application/json' --data-binary @- "$url" > /dev/null
}

handle_group() {
    local group="$1" url="$2"
    local name since count incident runs summary diagnosis status
    name=$(jq -r .alertname <<<"$group")
    since=$(jq -r .since <<<"$group")
    count=$(jq -r .count <<<"$group")

    if incident=$("$SCRIPTS/incident.sh" current "$name"); then
        echo "skip $name: incident still open at $incident"
        return
    fi

    runs=$(runs_today)
    if [[ "$DRY_RUN" == "true" ]]; then
        runs=$((runs + PLANNED))
        PLANNED=$((PLANNED + 1))
        if (( runs < DAILY_CAP )); then
            echo "would diagnose $name: $count firing since $since (claude run $((runs + 1)) of $DAILY_CAP today)"
        else
            echo "would record $name without diagnosis: $count firing since $since (daily cap of $DAILY_CAP reached)"
        fi
        return
    fi

    incident=$("$SCRIPTS/incident.sh" new "$name")
    {
        printf 'Opened by the alert poller. %s instance(s) firing since %s.\n\n```json\n' "$count" "$since"
        jq . <<<"$group"
        printf '```\n'
    } | "$SCRIPTS/incident.sh" append "$incident" > /dev/null

    if (( runs < DAILY_CAP )); then
        record_run "$name"
        status=0
        diagnosis=$(diagnose "$group" "$incident" 2>&1) || status=$?
        {
            printf 'Unattended diagnosis (claude -p, model %s, exit %s). Resume with /troubleshoot %s.\n\n' "$CLAUDE_MODEL" "$status" "$incident"
            printf '%s\n' "$diagnosis"
        } | "$SCRIPTS/incident.sh" append "$incident" > /dev/null
        summary=$(grep -m 1 '^SUMMARY: ' <<<"$diagnosis" | cut -c10- || true)
        [[ -n "$summary" ]] || summary="Diagnosis did not finish (exit $status). Run /troubleshoot."
    else
        printf 'Daily cap of %s claude runs reached; no diagnosis. Run /troubleshoot %s.\n' "$DAILY_CAP" "$incident" \
            | "$SCRIPTS/incident.sh" append "$incident" > /dev/null
        summary="Daily cap of $DAILY_CAP diagnoses reached. Run /troubleshoot."
    fi

    echo "opened $name: $incident"
    if ! post_discord "$url" "$(printf '**%s** firing since %s (%s instance(s))\n%s\nIncident: `%s`' "$name" "$since" "$count" "$summary" "$incident")"; then
        echo "Error: Discord post failed for $name" >&2
    fi
}

if [[ "${1:-}" == "filter" ]]; then
    shift
    NOW=$(date +%s)
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --now) NOW="${2:?}"; shift 2 ;;
            *) usage ;;
        esac
    done
    filter_alerts "$NOW"
    exit 0
fi

DRY_RUN="false"
PLANNED=0
ALERTS_FILE=""
NOW=$(date +%s)
take_context_flag "$@"
set -- ${ARGS[@]+"${ARGS[@]}"}
while [[ $# -gt 0 ]]; do
    case "$1" in
        --dry-run) DRY_RUN="true"; shift ;;
        --alerts-file) ALERTS_FILE="${2:?}"; shift 2 ;;
        --now) NOW="${2:?}"; shift 2 ;;
        *) usage ;;
    esac
done
[[ -n "$ALERTS_FILE" ]] || require_context

URL=""
if [[ "$DRY_RUN" != "true" ]]; then
    URL=$(webhook_url) || true
    if [[ -z "$URL" ]]; then
        echo "Error: no Discord webhook. Set DISCORD_WEBHOOK_URL or add keychain item service $KEYCHAIN_SERVICE, account $KEYCHAIN_ACCOUNT." >&2
        exit 2
    fi
fi

ALERTS=$(fetch_alerts)
GROUPS_JSON=$(filter_alerts "$NOW" <<<"$ALERTS")
if [[ -z "$GROUPS_JSON" ]]; then
    echo "no alerts qualify"
    exit 0
fi
while IFS= read -r group; do
    handle_group "$group" "$URL"
done <<<"$GROUPS_JSON"
