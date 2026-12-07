---
name: troubleshooting
description: Read-only method for diagnosing a live homelab incident, from one red evidence query to a fix the owner can merge or run. Use when something on the cluster is failing, crash-looping, alerting, stuck in Flux, or not updating after a merge.
---

# Troubleshooting

Live is the only running cluster and you cannot experiment on it. Every step here reads: queries, logs, renders, plans and upstream source. A fix reaches live as a PR. Anything that must touch live directly becomes a prepared command that the owner runs.

The shared scripts are in `.claude/scripts/`. Each takes `--context <cluster>`, never falls back to the default context, and exits 0 when green, 1 when red and 2 when it could not read the cluster. Use `--context live` unless the incident is on dev. Run them from the repo root.

Write as you go in the incident file (from `/troubleshoot`, or create one with `.claude/scripts/incident.sh new '<alert or symptom>'`). For each step, append the command and the output lines that mattered, under a timestamp.

## Steps

### 1. Go red

Run one read-only query that shows the symptom, and show the owner its output before you form any hypothesis.

- Default: `.claude/scripts/cluster-health.sh --context live [namespace]`. It checks nodes, pods, HelmReleases, Kustomizations, PVCs and unsilenced firing alerts.
- A firing alert: `.claude/scripts/promql.sh --context live query '<the alert expression>'`. Find the expression in the repo (`grep -rn '<AlertName>' kubernetes/`) or with `promql.sh --context live rules`.
- Live not updating after a merge: the first row of the pipeline trace in [reference.md](reference.md#pipeline-trace).

If the query comes back green, the reported symptom is not visible now. Show the output, say so, and ask the owner before you continue.

Done when the owner can see a command and the red line in its output that matches the reported symptom.

### 2. Build a timeline

Collect evidence around the red line. Use the [symptom table](reference.md#symptom-table) to choose the first checks.

- Events and state: `kubectl --context live -n <ns> describe pod <pod>`, `kubectl --context live -n <ns> get events --sort-by=.lastTimestamp`, `.claude/scripts/check-deployment-health.sh --context live <ns> <app>`.
- Logs: `kubectl --context live -n <ns> logs <pod> --previous` for a crash loop. Use `.claude/scripts/logql.sh --context live` for anything older than the current pod.
- Metrics: `.claude/scripts/promql.sh --context live`.
- Flux: `flux --context live get helmreleases -A`, `kubectl --context live -n flux-system describe helmrelease <name>`. HelmReleases live in `flux-system` and target the app namespace.
- Change history: `git log --since='<start>' -p -- <app or platform path>` and `gh pr list --state merged --search 'merged:>=<date>'`. Compare the running spec (`kubectl --context live get <kind> <name> -o yaml`) with the repo.

Done when you can state the first bad timestamp and the last change before it, each backed by output you ran.

### 3. Test hypotheses without touching live

For each hypothesis, say what evidence would refute it, then get that evidence:

- Render what Flux would apply: `mise exec -- task k8s:flate CMD=build CLUSTERS=live` renders every Kustomization and HelmRelease at the checked-out commit with Flux substitution. Select the object with `yq` and diff it against `kubectl --context live get <kind> <name> -o yaml`. Use `build all`, not `build hr`; see `.claude/rules/flate.md`.
- Upstream source: release notes, changelog, chart diff or code at the exact versions involved. Link every source you cite. For an image or chart bump, read the notes between the old and new version for breaking changes, removed settings, new required env vars and migrations.
- Plans: `task tg:plan-<stack>` for anything under `infrastructure/`.
- Dev: once the dev cluster exists (issue #2131), reproduce there with `--context dev`.

Keep asking why until the cause is a change that git, upstream or hardware explains. A fix that only raises a timeout or retry count, or that treats the symptom, is not the root cause yet. The [failure chains](reference.md#failure-chains) show the usual cascades.

Done when one hypothesis survives and each rejected one has the evidence that refuted it.

### 4. Prepare the fix

- Git fix: branch, commit with the evidence in the body, open a PR, and run the verify command from `CLAUDE.md`. Reverting the PR that caused it is often the safest fix.
- Live action: write the exact command for the owner, name the runbook in `docs/runbooks/` if one exists, and state what it changes. Do not run it. The cluster-guard hook blocks live mutations; if it blocks you, change the approach rather than work around it.
- A noisy alert with no fault behind it: fix the expression, `for` or aggregation first. A narrow Silence CR in a PR is the last resort, with the reason in the commit body.

Done when the fix is a PR link or a prepared command, and you have named the step 1 query that will turn green when it works.

### 5. Report

Write the report in this order:

1. **Outcome.** The root cause in one or two sentences, or that it is not yet known and what remains to rule out.
2. **Evidence.** The commands you ran and the key lines of their output. Link the upstream source for every claim about software outside this repo.
3. **Destructive paths.** Every delete, recreate, reboot, drain or data-loss path that any option involves, before any risk rating. Write "none" when there are none.
4. **Decision.** One decision for the owner, with your recommendation and its risk.
5. **Next command.** The exact command, and who runs it.

Append the report to the incident file. Leave the incident open; `/troubleshoot` closes it once the step 1 query is green after the fix and the owner agrees.

## Reference

[reference.md](reference.md) holds the symptom table, failure chains, how to reach Prometheus, Alertmanager, Loki and Hubble, the stalled HelmRelease reset, the pipeline trace and the rollback order. Read the section you need when a step points at it.
