---
name: retro
description: Retrospective on a resolved incident. Read the incident file, its PRs and the handoff notes, and turn each lesson into a concrete change to the repo (a check, a hook, a rule, a runbook fix, a Silence) for the owner to approve.
argument-hint: "[incident file or alert name]"
disable-model-invocation: true
---

# /retro

Incident: $ARGUMENTS

A lesson is only kept as a change that runs or loads on its own: a check, a hook, a path rule, an alert fix, a runbook fix. Prose memory (notes, CLAUDE.md paragraphs, "remember to") is not an outcome of this command.

## 1. Read the sources

- The incident file. No argument: `.claude/scripts/incident.sh resolved | head -n 1`. An alert name: `.claude/scripts/incident.sh resolved '<name>'`. A path: read it. If the incident is still open, say so and offer `/troubleshoot` instead.
- Every PR and commit the file links to: `gh pr view <n> --repo ionfury/homelab --json title,body,files,commits,reviews,comments` and `gh pr diff <n> --repo ionfury/homelab`.
- The handoff notes written while it was open: `ls -t ~/.homelab/handoff/*.md`, read those dated between its `opened` and `resolved` front matter.
- The alert's rule and any runbook the incident used: `grep -rn '<alert>' kubernetes/ docs/runbooks/`.

Done when you can tell the incident as a timeline: first signal, when it was noticed, each hypothesis, the fix, when it was green. Each entry has its source.

## 2. Find the lessons

Walk the timeline and look for these, in order of how much they would have saved:

- **Detection.** The alert fired late, never fired, or fired on noise. Fix the expression, `for` or aggregation first. A narrow Silence is the last resort.
- **Checks.** A mistake that a static check over the rendered tree could have caught. It goes into `task k8s:validate`, or a hook under `.claude/hooks/` with a case in `test-cluster-guard.py`.
- **Navigation.** Time spent finding a file, a touchpoint or the reason behind a setting. It becomes a line in the matching `.claude/rules/*.md` (a gotcha the code cannot show, scoped by `paths:`), or a pointer in a commit body.
- **Runbooks.** A step that was missing, wrong or stale, or a live mutation done by hand that should be a prepared step in `docs/runbooks/`.
- **Information.** Evidence that was slow or impossible to get. It becomes a read-only script in `.claude/scripts/` with `--context` and a pass/fail exit.
- **Decisions.** A trade-off the incident revealed. Hand it to `/decide`; do not write the ADR here.

For each lesson, find the cheapest change that would have caught or shortened the incident. Read what exists first: a check or rule that exists but did not fire is the finding, not a reason to add another.

Done when every hour between first signal and green is explained, and each explanation either has a change or a reason it needs none.

## 3. Propose

Show the owner the changes, most valuable first. For each: the file to create or edit, the exact diff or new content, the incident evidence it answers, and how it is tested (it fails on the incident's case). Wait for the owner to pick which ones to make.

## 4. Make them

- Work in a worktree on a new branch from `origin/main`, one PR per change unless two are inseparable.
- Each commit body carries the lesson: the incident, what happened, the evidence links. A Silence's reason lives only there.
- Run the verify command for each changed path from the root `CLAUDE.md` and show it passing. Push and open the PRs. The owner merges.
- Append the PR links to the incident file under a `## Retro` heading.

## 5. Report

1. **Outcome.** One line: how many changes were proposed, picked and opened.
2. **Evidence.** The timeline, with sources.
3. **Decision.** The change the owner skipped that you would still make, if any.
4. **Next command.** The PR links and the merge command for the owner.
