#!/bin/bash
set -euo pipefail

REPO="ionfury/homelab"

usage() {
    cat <<USAGE
Usage: $(basename "$0") [--repo <owner/name>]

Read-only list of open pull requests in $REPO, one tab-separated row each,
stacks first (each stack bottom-up), then the rest oldest first. Exits:
  0  no ready PR has failing checks or merge conflicts
  1  at least one ready PR has failing checks or merge conflicts
  2  usage error or GitHub could not be read

Columns: stack position, number, url, author, draft, base, update labels,
automerge (from the Renovate PR body), checks, mergeable, age in days,
top-level paths changed, title.
USAGE
    exit 2
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --repo) REPO="${2:-}"; shift; [[ $# -gt 0 ]] && shift ;;
        *) usage ;;
    esac
done
[[ -n "$REPO" ]] || usage

if ! prs=$(gh pr list --repo "$REPO" --state open --limit 100 \
    --json number,url,title,author,isDraft,baseRefName,headRefName,labels,body,statusCheckRollup,mergeable,createdAt,files 2>/dev/null); then
    echo "ERROR could not list pull requests in $REPO" >&2
    exit 2
fi

rows=$(printf '%s' "$prs" | jq -r '
    def checks:
        [.statusCheckRollup[]? | {name: (.name // .context), result: (.conclusion // .state // "")}] as $c
        | ([$c[] | select(.result == "FAILURE" or .result == "ERROR" or .result == "TIMED_OUT" or .result == "CANCELLED" or .result == "ACTION_REQUIRED") | .name] | unique) as $failed
        | ([$c[] | select(.result == "" or .result == "PENDING" or .result == "IN_PROGRESS" or .result == "QUEUED" or .result == "EXPECTED")] | length) as $pending
        | if ($c | length) == 0 then "none"
          elif ($failed | length) > 0 then "failing:" + ($failed | join(","))
          elif $pending > 0 then "pending:\($pending)"
          else "green" end;
    def automerge:
        ((.body // "") | capture("\\*\\*Automerge\\*\\*: (?<a>[A-Za-z ]+)") | .a | ascii_downcase | gsub(" by config"; "") | gsub("\\s+$"; "")) // "-";
    def paths:
        [.files[]?.path | split("/") | if length > 2 then .[0:2] | join("/") else .[0] end] | unique | join(",");
    . as $all
    | ([$all[].headRefName]) as $heads
    | def chain($base; $depth):
        [$all[] | select(.baseRefName == $base)] | sort_by(.number)[]
        | {pr: ., depth: $depth}, chain(.headRefName; $depth + 1);
      [$all[] | select(.baseRefName as $b | $heads | index($b) | not)] | sort_by(.number)[]
    | {pr: ., depth: 0}, chain(.headRefName; 1)
    | .pr as $p
    | ([$all[] | select(.baseRefName == $p.headRefName)] | length) as $children
    | (if .depth > 0 or $children > 0 then "stack:\(.depth + 1)" else "single" end) as $position
    | $p
    | [
        $position,
        "#\(.number)",
        .url,
        (if (.author.login | test("renovate")) then "renovate" else .author.login end),
        (if .isDraft then "draft" else "ready" end),
        .baseRefName,
        ([.labels[].name | select(startswith("type/") or . == "version-hold")] | join(",") | if . == "" then "-" else . end),
        automerge,
        checks,
        .mergeable,
        (((now - (.createdAt | fromdateiso8601)) / 86400) | floor | tostring),
        paths,
        .title
      ]
    | @tsv')

orphans=$(printf '%s' "$prs" | jq -r '
    [.[].headRefName] as $heads
    | .[] | select(.baseRefName != "main" and (.baseRefName as $b | $heads | index($b) | not))
    | "#\(.number) is based on \(.baseRefName), which has no open PR"')

printf 'position\tpr\turl\tauthor\tstate\tbase\tlabels\tautomerge\tchecks\tmergeable\tage_days\tpaths\ttitle\n'
[[ -n "$rows" ]] && printf '%s\n' "$rows"
if [[ -n "$orphans" ]]; then
    echo
    echo "not on main or an open PR:"
    printf '%s\n' "$orphans" | sed 's/^/        /'
fi

blocked=$(printf '%s\n' "$rows" | awk -F '\t' '$5 == "ready" && ($9 ~ /^failing/ || $10 == "CONFLICTING")' | wc -l | tr -d ' ')
echo
if [[ "$blocked" -gt 0 ]]; then
    echo "RESULT: RED ($blocked ready PRs failing checks or conflicting)"
    exit 1
fi
echo "RESULT: GREEN"
