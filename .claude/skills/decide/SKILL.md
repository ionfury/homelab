---
name: decide
description: Settle an architecture question with sourced options and a recommendation, then record the owner's choice as an ADR in docs/adr/ through a PR.
argument-hint: "<question>"
disable-model-invocation: true
---

# /decide

Question: $ARGUMENTS

## 1. Frame

- Read `.claude/rules/adr.md`. It decides what deserves an ADR and how to write one.
- Find what is already decided: `grep -il '<topic>' docs/adr/*.md`, then read every hit. Read `git log -S'<setting>'` and the commit bodies for the settings involved, and the code that implements the current choice.
- Restate the question as one decision with its constraints.

Done when you can name each ADR that covers the area, or say none does. If an ADR already decides this, say so: answering differently supersedes it, and that is the owner's call.

## 2. Gate

Check the decision against the three tests in `.claude/rules/adr.md`: hard to reverse, surprising without context, the result of a real trade-off. If it fails any of them, it belongs in a commit body, not an ADR. Give your answer with its evidence, skip to the report, and write no file.

## 3. Weigh the options

List two or three real options. One of them is always what the stack already runs or could already do. For each option, find:

- **Stack fit.** Deployable by Flux from git, runs on bare metal, overlaps with a tool already in the stack.
- **Operations.** Monitored through kube-prometheus-stack, a backup and restore path, upgrades through Renovate, the blast radius when it fails.
- **Failure.** What breaks when it is down, how it works under default-deny network policy, how it recovers.
- **Cost.** Maintenance over a year, and whether the complexity is worth what it teaches.

Every external claim (a feature, a limit, a version, a known bug) cites its source: upstream docs, the chart, the release notes or the code. Facts are your job; look them up instead of asking the owner.

## 4. Ask

Show the owner:

1. **Outcome.** The question and your recommended answer in one line.
2. **Evidence.** A table of the options against the four criteria, with source links, and the ADRs and commits you read.
3. **Destructive paths.** Any delete, recreate, reboot, drain or data migration the recommended option implies. "None" when there are none.
4. **Decision.** The options, your recommendation and why. If the owner wants to stress-test it first, they run `/grill-me`.

Wait for the owner's choice.

## 5. Record

- Work in a worktree on a new branch from `origin/main`.
- Write `docs/adr/NNNN-slug.md` as `.claude/rules/adr.md` describes, with the owner's choice. If it reverses an ADR, set the old one's `Status` frontmatter to `superseded by ADR-NNNN`.
- The commit body carries the options you rejected, why, and the sources.
- Push the branch and open a PR. The owner merges.

## 6. Report

1. **Outcome.** The decision, and the ADR file or why none was written.
2. **Evidence.** The sources and ADRs the decision rests on.
3. **Decision.** The next one this choice opens up, if any.
4. **Next command.** The PR link and `gh pr merge <n> --squash` for the owner, or the command that starts the work.
