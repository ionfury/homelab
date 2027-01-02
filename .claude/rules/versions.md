---
paths:
  - "kubernetes/**/versions.env"
  - "kubernetes/**/helm-charts.yaml"
  - "kubernetes/**/helmrelease.yaml"
  - "kubernetes/**/helmrepository.yaml"
  - ".github/renovate.json5"
  - ".github/version-holds.yaml"
  - ".renovate/**"
  - "infrastructure/modules/bootstrap/**"
---

# Versions and Renovate

`task k8s:validate` checks every `# renovate:` annotation against the managers in `.github/renovate.json5`, rejects floating tags that are not digest-pinned, and requires an annotation on every `*_version` key and every literal image tag. `task renovate:validate` checks the Renovate config.

## Which versions file

| Used by | File |
|---|---|
| Platform `helm-charts.yaml`, Terragrunt, tuppr, or shared with cluster releases | `kubernetes/platform/versions.env` |
| Only one cluster's releases or apps | `kubernetes/clusters/<cluster>/versions.env` |

Cluster versions override platform versions with the same key. Bootstrap charts are pinned separately in `infrastructure/modules/bootstrap` (#2126→#2127).

## Touchpoints for a tracked version

The `*_version=` line with its annotation directly above, the `${*_version}` reference in `helm-charts.yaml`, the resourceset or the HelmRelease, and sometimes a packageRule in `.github/renovate.json5` or `.renovate/automerge.json5`. Never hardcode a tag in values (#275).

## Gotchas

- Verify the newest stable tag from the registry (`skopeo list-tags`, the GHCR tags API, `git ls-remote --tags`) and match its `v` prefix exactly. Wrong tags and registries caused #254, #377, #892. Avoid pre-releases unless asked.
- Datasource: an HTTP Helm repo is `datasource=helm` plus `registryUrl`; an OCI chart is `datasource=docker` plus `packageName` without `oci://`.
- Charts change registry: Loki moved to its OSS registry (#878).
- Automerge rules are in `.renovate/automerge.json5` and the packageRules in `.github/renovate.json5`. Majors, garage-operator and the `talos-platform` group (Talos and Kubernetes) never automerge; read both files before saying anything else does or does not.
- A hold goes in `.github/version-holds.yaml` with a tracking issue (#583→#587). `docs/runbooks/version-holds.md` is the procedure.
- A major upgrade can leave renamed env vars and server-side apply leftovers behind (#1416, #1428).
