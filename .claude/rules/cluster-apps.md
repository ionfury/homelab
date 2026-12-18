---
paths:
  - "kubernetes/clusters/**"
---

# Cluster apps and config

## New app: touchpoints

Copy the pattern from `kubernetes/clusters/live/apps/paperless/`. A new app changes these together (#1615, #1642, #1646):

- `apps/<app>/`: `namespace.yaml`, `helmrelease.yaml`, `helmrepository.yaml`, `kustomization.yaml`, `canary.yaml`, `prometheus-rules.yaml`, `<app>-data-pvc.yaml`, `*-egress.yaml`.
- One input in `apps/apps-resourceset.yaml` with `dependsOn`.
- The version in `kubernetes/clusters/live/versions.env`, with a Renovate annotation.
- Database: `<app>-db-credentials.yaml` plus `config/database/{role-secrets,databases,cluster-roles-patch}.yaml`.
- SSO: `<app>-oidc-client-secret-replica.yaml`, `apps/authelia-prereqs/`, and the client in `apps/authelia/helmrelease.yaml`. `task k8s:validate` checks the registration.
- S3: `GarageBucket`, `GarageKey` and a `GarageReferenceGrant` in `kubernetes/platform/config/garage/`.
- Cache: the dragonfly password replica.

Replicas and their source allowlists are checked by `task k8s:validate`.

## Gotchas

- The namespace labels live in the app's own `namespace.yaml`: `network-policy.homelab/profile` and the `access.network-policy.homelab/*` labels. Without a profile the pods have no connectivity. Internal-only apps use `internal` or `internal-egress`; anything on the external gateway uses `standard`. UDP egress needs an explicit rule (#377→#456).
- App namespaces enforce `baseline` and warn on `restricted`; nothing checks app pods statically. Give pods a full security context. If the image runs as root, set `runAsUser: 65534`. Use writable `emptyDir` mounts instead of turning off `readOnlyRootFilesystem`. s6-overlay images fail under it (#273, #909).
- Flux `postBuild` substitutes `${VAR}` everywhere, including shell scripts in values. Escape shell variables as `$${VAR}` (#281, #1418, #586).
- `cluster-versions` overrides `platform-versions`: the later ConfigMap in `substituteFrom` wins.
- Live ResourceSet templates hardcode `kind: OCIRepository` in `sourceRef`. A `${source_kind}` there hides app and config changes from the flate diff (`.claude/rules/flate.md`).
- Routes use `parentRefs` to `internal` or `external` with `namespace: istio-gateway`. The HTTP-to-HTTPS redirect and wildcard certificates are platform-managed; do not add redirect routes or certificates.
- Velero exclusion is the label `velero.io/exclude-from-backup: "true"`, not an annotation (#1020, #1023). Bulk media PVCs carry it.
- The Istio ambient opt-out for VPN pods is the label `istio.io/dataplane-mode: none` (#428, #433, #438).
- Memory limits are generous; no CPU limits unless a workload abuses CPU (#201).
- Check the probe path and Host header against the app's docs (#270, #384, #695, #2120).

## Legacy layout

Apps not yet migrated use `charts/<app>.yaml` plus an entry in `resourcesets/helm-charts.yaml` plus `config/<app>/`. A legacy Helm release has four touchpoints: `versions.env`, `resourcesets/helm-charts.yaml`, `charts/<app>.yaml`, and the `cluster-values` configMapGenerator in `charts/kustomization.yaml` (#887, #278 missed the generator). A `values key not found` error means the file is missing from that generator.

Migrating an app into `apps/<app>/`:

1. Every legacy object is already prune-disabled (#2159). Ownership transfer between Flux owners races with garbage collection, so never remove that protection before the move converges.
2. `task k8s:migrate-app APPS='<app> ...'` moves own-namespace apps and fails unless the new HelmRelease, HelmRepository, values and config objects render identically to `origin/main`. `MODE=check` re-runs only the comparison. Shared namespaces (`ai`, `authelia`, `media`) need a base folder first and are not handled yet.
3. The new HelmRelease must declare `valuesFrom: []`, and the app's `kustomization.yaml` must carry both prune annotations. Server-side apply leaves fields owned by flux-operator on the live object otherwise, and the release fails with `key not found` once the values key is removed (#1428).
4. After the merge deploys, `.claude/scripts/check-app-migration.sh --context live --since <merge time> <app>...` must be green before the next migration merges.

## Cluster config

- Cluster-only resources go under `config/<subsystem>/` and are listed in `config/kustomization.yaml`, or get an input in `config/cluster-config-resourceset.yaml` when they need their own `dependsOn`.
- A Flux Kustomization `path` must be hardcoded per cluster. Substitution applies to the resources inside the path, not to the Kustomization spec (#182).
- Silences: `config/silences/<name>.yaml`, listed in `silences/kustomization.yaml` and reachable from `config/kustomization.yaml` (#1670). Live has none today; `kubernetes/clusters/dev/config/silences/` is the example. CRD shape: `kubernetes/clusters/references/silences.md`.
- `kubernetes/clusters/integration/` is a leftover; integration is gone.
