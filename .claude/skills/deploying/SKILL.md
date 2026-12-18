---
name: deploying
description: Method for adding a new app or platform Helm release to the homelab, copying the reference app, covering every touchpoint, proving it with validation and renders, and verifying the HelmRelease and canary on the cluster. Use when deploying anything new to kubernetes/.
---

# Deploying

`main` is what live runs. A new app reaches live when the owner merges its PR; Flux then builds it from the OCI artifact. You read, write on a branch, push and open the PR. You never merge, apply, or mutate live.

New apps have had a follow-up fix within five days in 33 of 38 PRs, almost always a missed touchpoint (Authelia client details, replica allowlists, DB grants, Garage grants, network profile, security context, `${VAR}` escaping). The steps below exist to catch those before the PR.

Cluster checks are in `.claude/scripts/`. Each takes `--context`, exits 0 green, 1 red, and 2 when it could not read the cluster. Exit 2 is unknown, never green.

## Steps

### 1. Read the pattern

Do not work from memory or old templates. Read the reference:

- A cluster app: every file in `kubernetes/clusters/live/apps/paperless/`, its input in `kubernetes/clusters/live/apps/apps-resourceset.yaml`, and its version line in `kubernetes/clusters/live/versions.env`. `kubernetes/clusters/live/apps/freshrss/` is a smaller second example. Reading these loads `.claude/rules/cluster-apps.md`, which holds the touchpoint map and gotchas.
- A platform release: `kubernetes/platform/helm-charts.yaml`, an existing `kubernetes/platform/charts/<release>.yaml` of a similar chart, `kubernetes/platform/kustomization.yaml`, `config.yaml` and `namespaces.yaml`. These load `.claude/rules/platform.md`.
- For a database, secret, S3 or cache need, read the matching paperless file and its source, which loads `.claude/rules/secrets-and-data.md`. For the namespace and egress files, `.claude/rules/network-policy.md`.
- Read the upstream docs for the app: port, health endpoint, data paths, the user it runs as, env vars, and SSO support. Cite them.
- For other homelabs' values for the same chart, find its registry path with `https://kubesearch.dev/?search=<chart>`, replace each `/` with `-` (`ghcr.io/grafana-helm-charts/grafana` becomes `ghcr.io-grafana-helm-charts-grafana`), and fetch `https://kubesearch.dev/hr/<that>` for links to their HelmRelease files. Treat them as examples, not facts about this repo.

Paperless carries transitional `prune: disabled` annotations in its `kustomization.yaml` from its migration. A new app does not copy them.

Done when you can list every file the app needs, each traced to a paperless file or a rule line, and the upstream facts with links.

### 2. Write it

Make every touchpoint from the map in one branch. Before writing a values key, read it in the chart's `values.yaml` at the pinned version (`helm show values <chart> --version <v>`). Before writing an image tag, confirm it exists (`skopeo list-tags docker://<image>`). Put the version in `versions.env` with its Renovate annotation, in the order `.claude/rules/versions.md` gives.

Optional touchpoints are not optional when the app uses the feature:

| The app uses | Also change |
|---|---|
| Postgres | `config/database/{role-secrets,databases,cluster-roles-patch}.yaml` and a db-credentials replica |
| SSO | `apps/authelia-prereqs/` and the client block plus `additionalSecrets` mount in `apps/authelia/helmrelease.yaml` |
| S3 | `GarageBucket`, `GarageKey`, and the grant in `kubernetes/platform/config/garage/` |
| Cache | the dragonfly password replica and the allowlist on its source |
| Any of the above | the matching `access.network-policy.homelab/*` label on `namespace.yaml` |

Commit with a body that says why each shared file changed.

Done when `git diff origin/main --stat` lists every file from step 1.

### 3. Prove it before the PR

- `task k8s:validate`, then `task k8s:validate-live`. Both exit 0. Validate already checks Authelia OIDC registration, replica type and allowlist, PrometheusRules, namespace PodSecurity and platform network policy coverage.
- Render what Flux will apply: `mise exec -- task k8s:flate CMD=diff CLUSTERS=live ARGS='--skip-kinds Secret'`. It renders against `origin/main` with Flux substitution and prints each new object in full. It must exit 0, and the diff must contain the app's objects and no change to an existing object you did not intend.
- In the rendered Deployment or StatefulSet, check the `securityContext` against the namespace's PodSecurity level, the probe path and port against upstream, and that every shell variable in values came out as a literal `${VAR}` (written `$${VAR}` in the repo; an unescaped one renders empty).
- Read the rendered HTTPRoute `parentRefs` and hostnames, and check the namespace profile fits the gateway (`.claude/rules/network-policy.md`).

Done when both validate tasks and the flate diff exit 0, and you can quote the rendered lines you checked.

### 4. Iterate on dev, or skip it

Check dev first: `kubectl --context dev get --raw /readyz`.

- It fails today. Dev is offline (ADR 0008) and returns as a disposable cluster once issue #2131 lands. Say "dev unreachable" with the error line in the report, and rely on step 3.
- If it answers, stop and ask the owner before using it. Dev's Flux tracks `refs/heads/main` at `kubernetes/clusters/dev`, which still uses the legacy layout, so a branch under `kubernetes/clusters/live/apps/` does not reach it as-is. Changes to the dev Terragrunt stack also reach shared systems (UniFi, commits to `main`, shared AWS) and need owner approval until #2131 is done. Mutations on dev itself need `--context dev`; never hand-apply with `helm install` or `kubectl apply`.

Done when dev was used and is green on step 6's checks, or you recorded why it was skipped.

### 5. Open the PR

Push and open it with `gh pr create --repo ionfury/homelab --base main`. The body is 2-3 sentences (what, why, how), plus the destructive paths from step 7.

Done when the PR exists and its checks are running.

### 6. Verify on the cluster

Run on dev if step 4 used it, and on live after the owner merges and Flux has reconciled (`kubectl --context live get kustomization -n flux-system <app>` shows the merge commit's revision):

- HelmRelease Ready: `kubectl --context live get helmrelease <app> -n flux-system -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}'` prints `True`. If it is not found, look it up with `kubectl --context live get helmrelease -A --field-selector metadata.name=<app>`.
- Pods: `.claude/scripts/check-deployment-health.sh --context live <namespace> <app>`.
- Canary: `.claude/scripts/check-canary.sh --context live <app>`.
- When it has secrets from SSM: `.claude/scripts/check-secret-sync.sh --context live <name> <namespace>`.
- When it has a ServiceMonitor: `.claude/scripts/check-servicemonitor.sh --context live <job>`.
- When anything above is red: `.claude/scripts/hubble-debug.sh --context live <namespace>` for drops, then `/troubleshoot`.

A red result after merge is fixed by another PR, never by hand on live.

Done when the HelmRelease is Ready and the canary is green. Nothing less is done.

### 7. List destructive paths

Before rating risk, list every path that deletes, recreates, restarts or drains something, or can lose data. A new app mostly creates, but its shared touchpoints do not:

- `apps/authelia/helmrelease.yaml` restarts Authelia, and SSO for every app is down while it rolls.
- `config/database/cluster-roles-patch.yaml` changes roles on the shared CNPG cluster.
- Replica secret `type` is immutable; fixing it means deleting the secret, which is an owner runbook step.
- A follow-up that changes a PVC's StorageClass or size, a StatefulSet's `volumeClaimTemplates`, or a selector recreates the resource.
- Renaming or removing the app's input in `apps-resourceset.yaml` prunes everything in its folder, PVCs included.

The step 3 flate diff is the evidence: every removed object and every changed field on an existing object is a path to list or explain. Write "none" only when that diff adds objects and changes nothing else.

## Report

1. **Outcome.** Deployed and green, PR open and awaiting merge, or blocked and by what. One or two sentences.
2. **Evidence.** The validate results, the rendered lines you checked, the dev finding, the step 6 commands with exit codes, and the PR link.
3. **Destructive paths.** From step 7, before any risk rating.
4. **Review.** The `pr-reviewer` findings and what you did about each, when `/deploy` ran it.
5. **Decision.** One decision for the owner with your recommendation and its risk (low, medium or high, and why).
6. **Next command.** The exact command and who runs it, for example `gh pr merge <n> --squash` for the owner, then `/deploy <app>` again to verify on live.
