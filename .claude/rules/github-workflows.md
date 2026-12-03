---
paths:
  - ".github/workflows/**"
  - ".github/actions/**"
  - ".mise.toml"
---

# GitHub Actions and the delivery pipeline

## Conventions

- Install tools with `jdx/mise-action@v5` from `.mise.toml`, not ad-hoc install steps.
- Path filters include the workflow file itself, `.mise.toml`, and every config file the job reads.
- Grant the minimum `permissions` per job. Every workflow has `workflow_dispatch`.

## Delivery pipeline

`build-platform-artifact.yaml` runs on pushes to `main` that touch `kubernetes/**`. It pushes an OCI artifact tagged with the next patch version and creates a GitHub Release. The live OCIRepository follows semver `>= 0.0.0`, set in `infrastructure/modules/config/main.tf`. There is no staging step; canaries on live are the post-deploy check (ADR 0007).

It fails or does nothing when: the push touched nothing under `kubernetes/`; the job lacks `packages: write` or `contents: write`; or the new tag is not higher than the current one.

Trace a change:

- `gh run list --workflow=build-platform-artifact.yaml`
- `kubectl --context live -n flux-system get ocirepository flux-system -o jsonpath='{.status.artifact.revision}'`
- `kubectl --context live -n monitoring get canaries`

Rolling back means reverting the PR so a newer artifact ships. Pinning the live OCIRepository is a live mutation: prepare it as a runbook step for the owner.
