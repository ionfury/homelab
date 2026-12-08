---
name: upgrading
description: Method for preparing a dependency or platform upgrade in the homelab, from release notes and compatibility to commits on the Renovate PR branch, sequencing against tuppr windows and holds, and a report that discloses every destructive path. Use for majors, Talos, Kubernetes, Longhorn, Flux, Cilium, garage-operator and held versions.
---

# Upgrading

`main` is what live runs. An upgrade reaches live when the owner merges its PR, and for Terragrunt inputs when the owner runs `task tg:apply-live`. You read, research, commit to the PR branch and push. You never merge, approve, apply, or mutate live.

Read `.claude/rules/versions.md` before you touch a versions file and `.claude/rules/storage-and-upgrades.md` before anything involving Talos, Kubernetes, Longhorn or tuppr. [reference.md](reference.md) has per-component notes; read the section for your component.

Cluster checks are in `.claude/scripts/`. Each takes `--context live`, exits 0 green, 1 red, and 2 when it could not read the cluster. Exit 2 is unknown, never green.

## Steps

### 1. Check the gates

Run these and keep the output for the report:

- `.claude/scripts/upgrade-state.sh --context live`: tuppr phase, failed nodes, node versions against the tuppr target, cordoned nodes.
- `.claude/scripts/longhorn-health.sh --context live`: volumes, nodes, disks, engine images.
- `.claude/scripts/cluster-health.sh --context live`: nodes, pods, Flux and firing alerts.

Then look for holds and their reasons:

- `.github/version-holds.yaml` and the `allowedVersions` rules in `.github/renovate.json5`.
- `gh issue list --repo ionfury/homelab --label version-hold --state open`.
- Why automerge is off: `git log --format='%h %s%n%b' -S'<depName>' -- .github/renovate.json5 .renovate/`. A commit body can name the condition for lifting it. For example, #2034 holds Talos and Kubernetes bumps until Longhorn v1.13.1 runs and every volume engine is upgraded.

A red gate does not stop research, but it blocks recommending a merge now. A hold whose condition is unmet blocks the upgrade; say what lifts it.

Done when you can say whether merging now is safe, and why, with the command that shows it.

### 2. Read upstream

Read the notes for every release between the current and the target version, not just the target. Cite each source with a link.

- Release notes and changelogs on GitHub (`gh release list -R <org>/<repo>`, `gh release view <tag> -R <org>/<repo>`), the project's upgrade guide, and its compatibility or support matrix.
- Charts: diff the default values between versions with `helm show values <chart> --version <old>` and `--version <new>` (for OCI, `oci://<packageName>`). Diff the chart templates at both tags in the chart's source repo when values alone do not explain a change.
- Confirm the target tag exists in the registry and matches the `v` prefix in use (`skopeo list-tags`, the GHCR tags API, or `git ls-remote --tags`).
- Compatibility: the chart's `kubeVersion` against `kubernetes_version`, the Talos support matrix for the Kubernetes version, CRD API versions this repo uses that the release removes, and the component's supported upgrade path (some only step one minor at a time).

Done when you have a table of each breaking or relevant change, what it means for this repo, and its source link. "No breaking changes" needs the links that show it.

### 3. Find the changes this repo needs

For every breaking change, find where this repo depends on it:

- `grep -rn` for the renamed or removed values key, env var, CRD kind or `apiVersion`, flag and setting, across `kubernetes/` and `infrastructure/`.
- Render before and after: `mise exec -- task k8s:flate CMD=diff ARGS='--skip-kinds Secret'` on the PR branch diffs live and dev against `origin/main`, CRDs included. Look for removed or renamed objects, changed selectors, StatefulSet `volumeClaimTemplates` and other immutable fields, and CRD schema or storage version changes. The PR's Flate comment shows the same diff after each push. `task k8s:validate` still runs the schema and policy checks.
- Terragrunt inputs: `talos_version`, `kubernetes_version`, `cilium_version`, `flux_version`, `flux_operator_version`, `gateway_api_version` and `prometheus_version` in `kubernetes/platform/versions.env` also feed `infrastructure/units/config`. For these, run `task tg:plan-live` on the branch; it asks the owner first. Show the plan summary.

Done when every breaking change maps to a file change, or to evidence that this repo does not use it.

### 4. Commit onto the PR branch

Work in a separate worktree so the current checkout stays put:

```
git fetch origin <branch>
git worktree add -b <branch> ../homelab-pr-<number> origin/<branch>
```

- Add new commits. Never amend, rebase or squash Renovate's commit, and never force-push. Renovate stops updating a branch once someone else commits to it ([docs](https://docs.renovatebot.com/updating-rebasing/)); say so in the report, because ticking its rebase box afterwards discards your commits.
- Each commit body says why, with the upstream link.
- With no Renovate PR, branch `upgrade/<component>-<version>` from `origin/main`, change the `*_version=` line under its annotation, and open the PR with `gh pr create --repo ionfury/homelab`.
- Run the verify command for every changed path from the table in `CLAUDE.md`, then push with `git -C ../homelab-pr-<number> push origin <branch>`.

Done when the branch has your commits, verify passes, and the push succeeded. Skip this step when nothing needs changing.

### 5. Sequence it

Decide when it should merge and what must come before or after. See [reference.md](reference.md#sequencing).

- tuppr upgrades Talos and Kubernetes in the maintenance windows in `kubernetes/platform/config/tuppr/`. Merging a bump arms the next window, not an immediate upgrade. Only one tuppr upgrade runs at a time.
- Never recommend merging a Talos, Kubernetes or Longhorn change while `upgrade-state.sh` or `longhorn-health.sh` is red.
- Order against other open PRs from `.claude/scripts/open-prs.sh`: a PR that this one depends on, or that touches the same component, goes first.

Done when you can name the merge moment (now, after a PR, after a window, or after a hold lifts) and why.

### 6. List destructive paths

Before rating risk, list every path that deletes, recreates, reboots or drains something, or can lose data. Use step 3's render diff and the component notes. Typical ones: tuppr draining and rebooting every node, a `talos_upgrade_trigger` change in a `tg:plan` (it reboots nodes outside tuppr), Longhorn replica rebuilds and engine upgrades, a StatefulSet or PVC template change that forces recreation, a chart major that renames resources (delete then create), CRD storage version changes, and anything that could make Flux uninstall Longhorn. Write "none" only when the render diff shows none.

Done when each path names the resource, what happens to it, and the evidence.

## Report

Write the report in this order:

1. **Outcome.** Ready to merge now, ready after a named event, or blocked and by what. One or two sentences.
2. **Evidence.** The gate commands and their key lines with exit codes, the upstream table with links, the render or plan diff summary, and what you pushed (commit hashes).
3. **Destructive paths.** From step 6, before any risk rating.
4. **Review.** The `pr-reviewer` findings and what you did about each, when `/upgrade` ran it.
5. **Decision.** One decision for the owner with your recommendation and its risk (low, medium or high, and why).
6. **Next command.** The exact command and who runs it, for example `gh pr merge 1935 --squash` for the owner, followed by `task tg:apply-live` when step 3 found Terragrunt inputs.
