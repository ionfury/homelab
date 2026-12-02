---
name: upgrade
description: Prepare a Renovate PR or component upgrade that Renovate will not automerge, from release notes to a reviewed PR the owner can merge, with windows, holds and destructive paths spelled out.
argument-hint: "<renovate PR number or URL, or component name>"
disable-model-invocation: true
---

# /upgrade

Target: $ARGUMENTS

## Resolve the target

- A PR number or URL: `gh pr view <n> --repo ionfury/homelab --json number,title,url,headRefName,labels,body,files,statusCheckRollup,mergeable`.
- A component name (for example `talos`, `longhorn`, `cilium`): find its `*_version=` line with `grep -rn '<name>' kubernetes/*/versions.env kubernetes/clusters/*/versions.env`, then look for an open Renovate PR for it with `gh pr list --repo ionfury/homelab --author app/renovate --search '<name>' --json number,title,url,headRefName`. If there is none, the upgrade starts from a new branch off `origin/main`.
- No argument: run `.claude/scripts/open-prs.sh`, list the rows whose automerge column is not `enabled`, and ask the owner which one.

## In scope

`/upgrade` is for what Renovate will not merge on its own: majors, the `talos-platform` group (Talos and Kubernetes), `garage-operator`, anything held in `.github/version-holds.yaml`, Longhorn, and Flux or Cilium when the owner names them. The PR body's `**Automerge**:` line is the authority for a Renovate PR. If it says enabled and the target is none of the above, say Renovate will merge it after its release age and stop, unless the owner asks to go on.

Done when you know the PR (or the new branch), the component, the current and target versions, and whether Renovate would automerge it.

## Prepare

Invoke the `upgrading` skill and follow it from step 1 with this target.

## Review

If the upgrade is non-trivial, launch the `pr-reviewer` agent on the PR before you report. Non-trivial means any of: you committed to the branch, a major version, Talos, Kubernetes, Longhorn, Flux, Cilium, a CRD or API version change, or a delete, recreate, reboot or drain path. Pass it the PR number and the destructive paths you found. Fix what it confirms, push, and include its findings and what you did about each in the report.

## Hand off

The owner merges the PR and, when the upgrade touches Terragrunt inputs, runs `task tg:apply-live`. Never merge, approve, or run either yourself.
