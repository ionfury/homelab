---
name: deploy
description: Add a new app or platform Helm release to the homelab, from the reference pattern to a reviewed PR, and confirm it on the cluster once it lands. Done means the HelmRelease is Ready and the canary is green.
argument-hint: "<app name>"
disable-model-invocation: true
---

# /deploy

App: $ARGUMENTS

## Resolve the target

- No argument: ask the owner which app to deploy and stop.
- Check that it is new: `grep -rln '<app>' kubernetes/clusters/live kubernetes/platform`. If it already exists, say where, and ask whether the owner wants an upgrade (`/upgrade <app>`) or a change to it instead.
- Decide where it belongs. Something only `live` runs, with its own namespace and UI, is a cluster app under `kubernetes/clusters/live/apps/<app>/`. Shared infrastructure every cluster needs is a platform Helm release under `kubernetes/platform/`. If unsure, ask.
- Find the upstream project, its chart (or the image, for the bjw-s `app-template` chart), and the latest release tag. Cite the links.

Done when you know the app name, cluster app or platform release, the chart or image, and the version, each with a source.

## Build

Work on a branch `deploy/<app>` from `origin/main` in its own worktree:

```
git fetch origin main
git worktree add -b deploy/<app> ../homelab-deploy-<app> origin/main
```

Invoke the `deploying` skill and follow it from step 1 with this target.

## Review

Launch the `pr-reviewer` agent on the PR before you report when the deploy is non-trivial. Non-trivial means any of: a database, SSO, S3 or cache touchpoint, a change to a shared file (`apps/authelia/helmrelease.yaml`, `config/database/`, `kubernetes/platform/`), a new platform release, or any delete, recreate, reboot or drain path. Pass it the PR number and the destructive paths you found. Fix what it confirms, push, and include its findings and what you did about each in the report.

## Hand off

The owner merges the PR. Never merge or approve it yourself. After the merge, rerun the `deploying` skill's verify step against live and report again.
