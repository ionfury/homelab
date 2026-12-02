---
name: grill-me
description: Interview the owner relentlessly about a plan or PR until every decision in it is settled.
argument-hint: "[PR number, issue number, file path, or nothing for the plan in this conversation]"
disable-model-invocation: true
---

# /grill-me

Target: $ARGUMENTS

## 1. Load the target

- A PR: `gh pr view <n> --repo ionfury/homelab --json title,body,files,headRefName` and `gh pr diff <n> --repo ionfury/homelab`.
- An issue: `gh issue view <n> --repo ionfury/homelab --comments`.
- A path: read it.
- Nothing: the plan discussed in this conversation.

Then read what the target touches: the ADRs in `docs/adr/` for its area, the `.claude/rules/*.md` whose `paths:` match its files, and `git log -S` for any setting it changes.

## 2. Map the design tree

Every decision in the target branches into the decisions that hang off it. In this repo, check every branch for:

- An ADR it contradicts or silently supersedes.
- Who runs each step: Claude, or the owner (merges, `task tg:apply-*`, live mutations, irreversible steps). See the table in the root `CLAUDE.md`.
- Each delete, recreate, reboot or drain path, and its undo.
- Touchpoints missed: the rules files list what else must change alongside these paths.
- How it is verified: which check goes red before and green after, and which canary covers it on live.
- Rollback once it is merged and Flux has applied it.

## 3. Grill in rounds

The **frontier** is every decision whose prerequisites are settled. Ask the whole frontier in one round, numbered, each with your recommended answer:

```
**Q1. <title>**: <question, with the options>

Recommended: <your answer>
```

Word each question so "yes" accepts your recommendation. A question that depends on another question in the same round waits for a later round.

Facts are your job: look up anything the repo, the clusters (read-only), GitHub or upstream sources can answer, and cite it. Decisions are the owner's: ask, then wait for their answers before the next round. Each answer moves the frontier; recompute it and ask again.

Done when the frontier is empty: every branch visited, nothing silently assumed.

## 4. Confirm

Summarise the settled decisions as a list, then ask the owner to confirm the shared understanding. Make no changes until they do. Then give the next command: the edits to the PR branch, `/decide` for a decision that deserves an ADR, or `/runbook` for a live step.
