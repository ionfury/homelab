---
name: handoff
description: Close out a session. Update the GitHub issues and incident files it touched, and write a short next-session note that links to PRs, issues, incidents, branches and worktrees instead of restating them.
argument-hint: "[anything the next session must know]"
disable-model-invocation: true
---

# /handoff

Owner's note: $ARGUMENTS

The next session starts cold. Leave it pointers, not a story. Everything you write here either lives in GitHub, in an incident file, or in one note under `~/.homelab/handoff/`. Never write the note inside the repo.

## 1. Gather what the session touched

From this conversation and the repo, list:

- PRs opened, pushed to or reviewed: `gh pr list --repo ionfury/homelab --author @me --state all --limit 20 --json number,title,url,state,headRefName,updatedAt`
- Issues read, worked on or referenced. Look each one up: `gh issue view <n> --repo ionfury/homelab --json number,title,url,state,labels`
- Incident files opened or worked on: `.claude/scripts/incident.sh list`
- Branches and worktrees with work on them: `git worktree list` and `git status --short` in each one you used.

Done when every item has a link or a path. Uncommitted changes in a worktree are a finding; say so, do not commit them here.

## 2. Update the issues

For each issue the session moved, post one comment: what changed, with links to the PRs, commits or incident files. No restated diffs.

- `gh issue comment <n> --repo ionfury/homelab --body '<text>'`
- Work done and merged: `gh issue close <n> --repo ionfury/homelab --reason completed --comment '<links>'`
- Work done but waiting on the owner's merge: comment only. The merge closes it.
- Priority or status changed: `gh issue edit <n> --repo ionfury/homelab --add-label <label> --remove-label <label>`. Use labels that exist: `gh label list --repo ionfury/homelab`.

Do not open new issues. If the session found planned work with no issue, put it in the decision below and let the owner file it.

## 3. Update the incidents

Go through `.claude/scripts/incident.sh` only.

- The alert no longer fires and its checks are green: append the outcome and the fixing PR to the file, then `.claude/scripts/incident.sh resolve <file>`.
- Still open: append the current state, the last evidence command and the next step.

## 4. Write the next-session note

Write `~/.homelab/handoff/<YYYY-MM-DD-HHMM>.md` (UTC). `/status` reads the newest one. Keep it under 30 lines:

```
# Handoff <YYYY-MM-DD HH:MM>Z

Outcome: <one line>

## Open
- <PR link> <state, what blocks it>
- <issue link> <state>
- <incident file path> <state>

## Local
- <worktree path> on <branch>, <clean | uncommitted changes>

## Next
<the exact next command and who runs it>
```

Only links, paths and one-line states. If the owner passed a note, put it under `## Next` as written.

## 5. Report

1. **Outcome.** One line: what the session finished and what is still open.
2. **Evidence.** The issue comments and closes, the incident files changed, and the note path.
3. **Decision.** The one thing the owner should decide before the next session, with your recommendation.
4. **Next command.** The exact command to run first next time, usually `/status`.
