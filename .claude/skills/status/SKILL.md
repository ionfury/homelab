---
name: status
description: Read-only morning sweep of live and the repo. Firing alerts, Flux, nodes, Longhorn, open PRs with merge order and risk, planned work in GitHub issues, and open local incidents, ending in one decision and the next command.
disable-model-invocation: true
---

# /status

Everything here reads. Do not reconcile, restart, merge, label, comment or edit anything. If a check is red, report it; fixing it is `/troubleshoot` or `/upgrade`.

## 1. Sweep

Run these from the repo root, in parallel. Each script exits 0 green, 1 red and 2 when it could not read its source. Exit 2 means unknown, never green: say which source you could not read.

- `.claude/scripts/cluster-health.sh --context live`: nodes, pods, HelmReleases, Kustomizations, PVCs and unsilenced firing alerts.
- `.claude/scripts/longhorn-health.sh --context live`: volumes, Longhorn nodes and disks, engine images, backup target, and which engine versions volumes run.
- `.claude/scripts/open-prs.sh`: one row per open PR, stacks bottom-up, then the rest oldest first.
- `gh issue list --repo ionfury/homelab --state open --limit 50 --json number,title,url,labels,updatedAt`
- `.claude/scripts/incident.sh list`: unresolved incident files, newest first. Read the front matter and the last few lines of each.
- `ls -t ~/.homelab/handoff/*.md | head -n 1`: the last session's `/handoff` note. Read it and follow its links; no note means none was written.

Done when every source has a result or a stated reason it has none.

## 2. Link what you found

- A firing alert or red check that matches an open incident file belongs to that incident. One with no incident file is new.
- An open incident whose alert no longer fires and whose checks are green is probably over. Say so; only `/troubleshoot` resolves it.
- A red check that an open PR or issue already addresses (for example a Longhorn engine version behind its issue) is known work, not a new fault.
- A `version-hold` issue titled "resolved" means the hold can be lifted, following `docs/runbooks/version-holds.md`.

## 3. Rate the PRs

For each PR, write a risk of low, medium or high and why. Do not read release notes here; that is `/upgrade`. Use what the row shows: labels, paths, checks, automerge and title.

- High: Talos, Kubernetes, Longhorn, Flux, Cilium, anything under `infrastructure/` (it needs `task tg:apply-live`), databases and other stateful apps on a major bump, and the monitoring stack on a major bump.
- Medium: a major bump of a stateless app, CI or tooling on a major bump, and repo changes that touch `kubernetes/platform/`.
- Low: docs, `.claude/`, and changes CI fully covers.

Before you give any risk, list every path in the PR that could delete, recreate, reboot or drain something: a Talos or Kubernetes version (node reboots and drains through tuppr), a Longhorn upgrade (engine upgrades on attached volumes), a StatefulSet or PVC template change (recreate), a chart major that renames resources (delete and create). Write "none seen" when the row shows none. Mark these as possible, not confirmed; `/upgrade` confirms them.

Merge order:

1. Stacked PRs bottom-up. Only the bottom of a stack can merge now.
2. Low risk with green checks, oldest first.
3. Medium, then high, one at a time, with the canary green on live between them.
4. PRs with failing checks or conflicts go last, with what blocks them. Drafts are listed but never ordered.

Renovate PRs with automerge disabled are the work for `/upgrade <number>`. Automerging PRs need nothing unless their checks fail.

Done when every PR has a position, a risk and a reason.

## 4. Report

Write the report in this order. Keep it to one screen when everything is green.

1. **Outcome.** One line: green, or the red items by name. Then one line each for alerts, Flux, nodes, Longhorn, incidents.
2. **Evidence.** The commands you ran and the RED lines from their output, and the exit code of each.
3. **Open PRs.** A table in merge order with columns: order, PR as a clickable link (`[#1234](url)`), title, risk, destructive paths, checks, next step. Drafts and blocked PRs at the bottom.
4. **Planned work.** Open issues by priority label as clickable links, one line each. Skip the Dependency Dashboard.
5. **Destructive paths.** Every delete, recreate, reboot or drain path from the sections above, before the decision. "None" when there are none.
6. **Decision.** The one thing the owner should do first, with your recommendation and its risk. A red live check outranks any PR.
7. **Next command.** The exact command and who runs it, for example `/troubleshoot KubePodCrashLooping`, `/upgrade 2042` or `gh pr merge 2134 --squash` for the owner.
