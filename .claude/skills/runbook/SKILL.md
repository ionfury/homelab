---
name: runbook
description: Walk a runbook in docs/runbooks/ one prepared command at a time. Disclose what each step changes and wait for the owner's go before any mutation.
argument-hint: "<runbook name or path> [values, for example VOL=pvc-123 NS=media]"
disable-model-invocation: true
---

# /runbook

Runbook and values: $ARGUMENTS

You prepare; the owner mutates. You run read-only commands yourself. Every command that changes a cluster or a shared system is run by the owner, or by you once with the owner's approval token. The owner's "go" covers one step, never the rest of the runbook.

## 1. Load the runbook

- Resolve the name against `ls docs/runbooks/`. `_template-*.md` files are templates, not runbooks. No argument: list the runbooks and ask which one.
- Read the whole runbook and the runbooks it links to. Note its age with `git log -1 --format='%h %ad' -- <file>`.
- Check that what it names still exists: clusters, namespaces, resources, tools, scripts. Runbooks predate the current setup; `integration` is gone, `live` is the only running cluster (ADR 0008), and infrastructure runs only through `task tg:*`. Verify with a read-only query or a grep, not from memory.
- Fill every placeholder (`<namespace>`, `$VOL`, `APPS=(...)`) from the arguments, the open incident (`.claude/scripts/incident.sh latest`) or read-only queries. Ask the owner only for values you cannot look up.
- Split the runbook into steps, one per command block, in order. Give each step a class:
  - **read**: `get`, `describe`, `logs`, `events`, `top`, `flux get`, `talosctl get`/`dmesg`/`logs`, `hubble observe`, the `.claude/scripts/` checks.
  - **mutation**: anything that changes a cluster, GitHub, GHCR, UniFi, AWS or a node, and can be undone.
  - **irreversible**: deletes, recreates, reboots, drains, wipes, scaling a stateful app to zero, removing finalizers, `xfs_repair`, pushed tags, anything with no clean undo.
  - **interactive**: needs a TTY or a browser (`-it`, a debug shell, IPMI, a web UI). The owner does it in their own terminal.

Done when every step has its literal commands with values filled in, a class, an undo (or "none"), and the output the runbook expects. A step that names something that no longer exists is a finding: stop and report it instead of guessing a replacement.

## 2. Show the plan

Before you run anything, show the owner:

1. **Outcome.** What the runbook achieves, on which cluster, and for which resources.
2. **Destructive paths.** Every delete, recreate, reboot or drain path in the plan, by step, and what is lost if it goes wrong (an outage, data, a node). "None" when there are none.
3. **Steps.** A table: number, class, what it changes, undo.
4. **Decision.** Start or stop, with your recommendation and its risk.

Wait for the owner's go on the plan.

## 3. Walk the steps

For each step, in order:

1. Prepare the literal command. Each Bash call is a fresh shell, so write the values in instead of relying on an `export` from an earlier step. Pass `--context live` to `kubectl` and `flux` and `--kube-context live` to `helm`; the cluster guard and the audit log read it. A Terragrunt or `tofu` step becomes the matching `task tg:*` command.
2. Show the command, what it changes, its undo and the expected output.
3. Run it by class:
   - **read**: run it and show the key output.
   - **mutation** or **irreversible**: wait for the owner's go on this step. Then either the owner runs it from the prompt with `! <command>`, or the owner runs `! touch /tmp/claude-mutation-approved` and you run exactly the command you showed, once. The token covers one Bash call; a step with two mutating calls needs two approvals.
   - **interactive**: give the owner the command and wait for them to paste the output.
4. Compare the output with what the runbook expects. On a mismatch, stop. Report what differed and offer `/troubleshoot`; do not improvise a fix.

Done when every step ran and the runbook's verification passed, or the owner stopped the walk.

## 4. Record

- An incident is open for this: append the steps you ran, their commands and the key output to the incident file.
- The runbook was wrong (a stale command, a missing step, the wrong expected output): after the walk, fix it on a branch from `origin/main` and open a PR. The commit body says what went wrong during the walk.

## 5. Report

1. **Outcome.** One line: done, or stopped at step N and why.
2. **Evidence.** Each step's command and key output, and who ran it.
3. **Destructive paths.** The ones that ran and the ones still ahead.
4. **Decision.** The one thing the owner decides next, with your recommendation.
5. **Next command.** The exact command and who runs it.
