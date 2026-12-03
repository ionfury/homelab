#!/bin/bash
set -euo pipefail

DIR="${HOMELAB_INCIDENTS_DIR:-$HOME/.homelab/incidents}"

usage() {
    cat <<USAGE >&2
Usage: $(basename "$0") <command>

Incident files live in $DIR as <alert>-<YYYY-MM-DD>.md.
A file is resolved only when its front matter has the line "status: resolved".

Commands:
  latest            Print the newest unresolved incident file; exit 1 if there is none
  list              Print every unresolved incident file, newest first
  find <term>       Print the newest unresolved file whose name contains <term>; exit 1 if none
  resolved [term]   Print resolved files, newest first, optionally only names containing <term>; exit 1 if none
  current <alert>   Print the newest unresolved file for exactly this alert; exit 1 if none
  new <alert>       Create <alert>-<today>.md with status: open, reopen it if it was resolved, and print it
  append <file>     Append stdin to an incident file under a timestamp heading
  resolve <file>    Set status: resolved and stamp the resolved time
USAGE
    exit 2
}

is_resolved() {
    awk 'NR == 1 && $0 != "---" { exit 1 } NR > 1 && $0 == "---" { exit 1 } $0 == "status: resolved" { found = 1; exit 0 } END { exit found ? 0 : 1 }' "$1"
}

unresolved() {
    [[ -d "$DIR" ]] || return 0
    local file
    while IFS= read -r file; do
        [[ -n "$file" ]] || continue
        is_resolved "$file" || printf '%s\n' "$file"
    done < <(ls -t "$DIR"/*.md 2>/dev/null || true)
}

resolved_files() {
    [[ -d "$DIR" ]] || return 0
    local file
    while IFS= read -r file; do
        [[ -n "$file" ]] || continue
        if is_resolved "$file"; then
            printf '%s\n' "$file"
        fi
    done < <(ls -t "$DIR"/*.md 2>/dev/null || true)
}

slug() {
    printf '%s' "$1" | sed -E 's/[^A-Za-z0-9]+/-/g; s/^-+//; s/-+$//' | cut -c1-60
}

matching() {
    local term="$1" file
    while IFS= read -r file; do
        if basename "$file" | grep -qiF -- "$term"; then
            printf '%s\n' "$file"
        fi
    done
}

[[ $# -ge 1 ]] || usage

case "$1" in
    latest)
        file=$(unresolved | head -n 1 || true)
        [[ -n "$file" ]] || exit 1
        printf '%s\n' "$file"
        ;;
    list)
        unresolved
        ;;
    find)
        [[ $# -eq 2 ]] || usage
        file=$(unresolved | matching "$(slug "$2")" | head -n 1 || true)
        [[ -n "$file" ]] || exit 1
        printf '%s\n' "$file"
        ;;
    resolved)
        [[ $# -le 2 ]] || usage
        if [[ $# -eq 2 ]]; then
            files=$(resolved_files | matching "$(slug "$2")" || true)
        else
            files=$(resolved_files)
        fi
        [[ -n "$files" ]] || exit 1
        printf '%s\n' "$files"
        ;;
    current)
        [[ $# -eq 2 ]] || usage
        name=$(slug "$2")
        [[ -n "$name" ]] || usage
        file=$(unresolved | grep -E "/${name}-[0-9]{4}-[0-9]{2}-[0-9]{2}\.md$" | head -n 1 || true)
        [[ -n "$file" ]] || exit 1
        printf '%s\n' "$file"
        ;;
    append)
        [[ $# -eq 2 && -f "$2" && "$(cd "$(dirname "$2")" && pwd -P)" == "$(cd "$DIR" && pwd -P)" ]] || usage
        {
            printf '\n## %s\n\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
            cat
        } >> "$2"
        printf '%s\n' "$2"
        ;;
    new)
        [[ $# -eq 2 ]] || usage
        name=$(slug "$2")
        [[ -n "$name" ]] || usage
        mkdir -p "$DIR"
        file="$DIR/$name-$(date -u +%Y-%m-%d).md"
        if [[ ! -e "$file" ]]; then
            printf -- '---\nalert: %s\nstatus: open\nopened: %s\n---\n\n# %s\n\n' \
                "$2" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$2" > "$file"
        elif is_resolved "$file"; then
            stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
            tmp=$(mktemp)
            awk -v stamp="$stamp" '
                NR == 1 && $0 == "---" { infm = 1; print; next }
                infm && $0 == "---" { print "reopened: " stamp; infm = 0; print; next }
                infm && /^status:/ { print "status: open"; next }
                infm && /^(resolved|reopened):/ { next }
                { print }
            ' "$file" > "$tmp"
            mv "$tmp" "$file"
        fi
        printf '%s\n' "$file"
        ;;
    resolve)
        [[ $# -eq 2 && -f "$2" ]] || usage
        stamp=$(date -u +%Y-%m-%dT%H:%M:%SZ)
        tmp=$(mktemp)
        awk -v stamp="$stamp" '
            NR == 1 && $0 == "---" { infm = 1; print; next }
            NR == 1 { print "---"; print "status: resolved"; print "resolved: " stamp; print "---"; print; next }
            infm && $0 == "---" { if (!done) { print "status: resolved" } print "resolved: " stamp; infm = 0; print; next }
            infm && /^status:/ { print "status: resolved"; done = 1; next }
            infm && /^resolved:/ { next }
            { print }
        ' "$2" > "$tmp"
        mv "$tmp" "$2"
        printf '%s\n' "$2"
        ;;
    *)
        usage
        ;;
esac
