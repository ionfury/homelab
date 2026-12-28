---
paths:
  - "kubernetes/clusters/**"
---

# Cluster apps and config

## New app: touchpoints

Copy the pattern from `kubernetes/clusters/live/apps/paperless/`. A new app changes these together (#1615, #1642, #1646):

- `apps/<app>/`: `namespace.yaml`, `helmrelease.yaml`, `helmrepository.yaml`, `kustomization.yaml`, `canary.yaml`, `prometheus-rules.yaml`, `<app>-data-pvc.yaml`, `*-egress.yaml`.
- One input in `apps/apps-resourceset.yaml` with `dependsOn`.
- An app whose pods call each other: explicit ingress and egress rules in its `network-policy.yaml`. Nothing allows traffic within a namespace by default.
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
- Do not label a new namespace `istio.io/dataplane-mode: ambient`. The mesh is being retired (ADR 0034), and it hides real ports from Cilium.
- Until then, the Istio ambient opt-out for VPN pods is the label `istio.io/dataplane-mode: none` (#428, #433, #438).
- Memory limits are generous; no CPU limits unless a workload abuses CPU (#201).
- Check the probe path and Host header against the app's docs (#270, #384, #695, #2120).

## Shared namespaces

`ai`, `authelia` and `media` hold several releases. Their namespace and shared objects (secrets, PVCs, policies, shared rules and dashboards) live in a base folder registered with `base: true` in `apps/apps-resourceset.yaml`: `apps/ai/` (input `ai-prereqs`), `apps/authelia-prereqs/` and `apps/media/` (input `media-prereqs`). Each release in the namespace has its own `apps/<app>/` and its input `dependsOn` the base. A base input has no HelmRelease health check.

Migrated HelmReleases declare `valuesFrom: []` on purpose: it took ownership of the field from flux-operator when the legacy `cluster-values` ConfigMap went away (#1428). Leave it in place.

## Cluster config

- Cluster-only resources go under `config/<subsystem>/` and are listed in `config/kustomization.yaml`, or get an input in `config/cluster-config-resourceset.yaml` when they need their own `dependsOn`.
- A Flux Kustomization `path` must be hardcoded per cluster. Substitution applies to the resources inside the path, not to the Kustomization spec (#182).
- Silences: `config/silences/<name>.yaml`, listed in `silences/kustomization.yaml` and reachable from `config/kustomization.yaml` (#1670). Live has none today; `kubernetes/clusters/dev/config/silences/` is the example. CRD shape: `kubernetes/clusters/references/silences.md`.
- `kubernetes/clusters/integration/` is a leftover; integration is gone.
