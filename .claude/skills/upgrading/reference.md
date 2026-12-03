# Upgrading reference

## Contents

- [What Renovate merges on its own](#what-renovate-merges-on-its-own)
- [Sequencing](#sequencing)
- [Talos](#talos)
- [Kubernetes](#kubernetes)
- [Longhorn](#longhorn)
- [Cilium](#cilium)
- [Flux](#flux)
- [Other components with history](#other-components-with-history)

## What Renovate merges on its own

Read `.renovate/automerge.json5` and the packageRules in `.github/renovate.json5` before you say anything automerges or not. Today, patch, minor and digest updates automerge after their `minimumReleaseAge`. Majors and `garage-operator` never automerge. The `talos-platform` group (Talos and Kubernetes) is set to `automerge: false` (#2034). The `cilium`, `gateway-api` and `flux` groups are set to `automerge: true`. Longhorn has no rule of its own, so its minors and patches automerge. For a given PR, the `**Automerge**:` line in its body is what Renovate decided.

## Sequencing

- tuppr runs one upgrade at a time and refuses to start a second while one is active ([coordinator.go](https://github.com/home-operations/tuppr/blob/main/internal/controller/coordination/coordinator.go)). Editing the target during the `PreHook`, `Draining`, `Upgrading`, `Rebooting` or `PostHook` phases is unsafe ([shared_types.go](https://github.com/home-operations/tuppr/blob/main/api/v1alpha1/shared_types.go)). `upgrade-state.sh` goes red in those phases.
- The windows are in `kubernetes/platform/config/tuppr/talos-upgrade.yaml` and `kubernetes-upgrade.yaml`. Read them for the current day and time rather than assuming.
- Talos before Kubernetes when both move: check the target Talos release supports both the current and the target Kubernetes version.
- Do not let a Longhorn upgrade and a tuppr window overlap. Drains cause replica rebuilds, and a Longhorn upgrade restarts the components doing the rebuilding.
- After a Longhorn upgrade, volume engines stay on the old engine image until they are upgraded. `longhorn-health.sh` prints the engine images in use. #2034 makes the Talos and Kubernetes hold depend on this.
- A merged change to a Terragrunt input does nothing to the nodes' machine config until the owner runs `task tg:apply-live`. Say whether the apply should come before or after the tuppr window. For `talos_version`, it comes after: an apply while nodes are still on the old version fires `null_resource.talos_upgrade_trigger`, which upgrades and reboots them through `talosctl` without tuppr's drain and health gates (#2132).

## Talos

- Bump: `talos_version` in `kubernetes/platform/versions.env`. It feeds the tuppr `TalosUpgrade` and the Terragrunt config unit.
- Upgrade path: only adjacent minors are tested; go through the latest patch of each intermediate minor ([Talos upgrade docs](https://docs.siderolabs.com/talos/v1.14/configure-your-talos-cluster/lifecycle-management/upgrading-talos), use the target version's page). A Talos upgrade does not upgrade Kubernetes.
- Support matrix: [docs.siderolabs.com](https://docs.siderolabs.com/talos/v1.14/getting-started/support-matrix), again at the target version.
- Destructive paths: tuppr drains and reboots every node one at a time in the window. Each drain moves pods and triggers Longhorn rebuilds. Talos owns the drain; `drainTimeout` and the share-manager health gates are there because of #1647, #1856, #1862 and #1997.
- The installer image comes from the Image Factory schematic in `infrastructure/modules/talos/`. A kernel bump can break apps that touch the network stack (#425).
- Changing extensions or kernel args changes the schematic ID, and the next `task tg:apply-live` upgrades every node through `talosctl` via `null_resource.talos_upgrade_trigger`, outside tuppr. Disclose any `talos_upgrade_trigger` change in the plan as a reboot path.
- Held versions: see `.github/version-holds.yaml`. The Talos Terraform provider is held separately from the Talos OS.

## Kubernetes

- Bump: `kubernetes_version` in `kubernetes/platform/versions.env`, feeding the tuppr `KubernetesUpgrade` and Terragrunt.
- One minor at a time, and kubelets never newer than the API server ([version skew policy](https://kubernetes.io/releases/version-skew-policy/)). Check removed APIs in the target's changelog against `grep -rn 'apiVersion:' kubernetes/`.
- Check every chart's `kubeVersion` constraint that the target might break.
- Destructive paths: control-plane components and kubelets restart on every node. Read the target's Talos Kubernetes upgrade notes for what else it touches.

## Longhorn

- Bump: `longhorn_version` in `kubernetes/platform/versions.env`, consumed by `kubernetes/platform/helm-charts.yaml`.
- Upgrade path: one minor at a time, and no downgrades once an upgrade succeeds ([Longhorn upgrade docs](https://longhorn.io/docs/1.13.0/deploy/upgrade/), use the target version's page). A failed unsupported upgrade can be reverted; a successful one cannot.
- Losing the Longhorn HelmRelease destroys every volume. Never rename or remove its entry, change its `dependsOn` in a way that uninstalls it, or let Flux recreate it.
- Settings move between versions: 1.11 moved the backup target to `defaultBackupStore` (#450). Diff `helm show values` between versions and grep `kubernetes/platform/charts/longhorn.yaml` and `kubernetes/platform/config/longhorn/` for each renamed key.
- Destructive paths: manager and instance-manager restarts; engine upgrades on attached volumes; replica rebuilds. Name the volumes with one replica, since they have no redundancy during a rebuild.

## Cilium

- Bump: `cilium_version` in `kubernetes/platform/versions.env`. Flux deploys it, and Terragrunt renders it into the control-plane `inlineManifests` of the Talos machine config (#2124). Run `task tg:plan-live` and expect a diff on the talos unit.
- The shared values file feeds both renders, so a values change lands in both.
- Destructive paths: agent restarts on every node, which can drop connections; read the upgrade notes for the target minor.

## Flux

- Bump: `flux_version` and `flux_operator_version` in `kubernetes/platform/versions.env`. Both also feed `infrastructure/modules/bootstrap`.
- Read the release notes for API version graduations and removals, then `grep -rn 'toolkit.fluxcd.io/' kubernetes/` for each removed version.
- Destructive paths: controllers restart; reconciliation pauses briefly. A removed API version breaks every object that still uses it.

## Other components with history

- `garage-operator`: never automerges because upgrades caused migration outages (v0.5.11 to v0.6.1 in #1108). Read every migration note.
- PostgreSQL in CNPG: pinned to major 18 in `.github/renovate.json5`; a major upgrade means a deliberate rebuild or `pg_upgrade`, not a version bump.
- Loki: the chart moved to the Grafana community registry (#878). Check `registryUrl` in the annotation against the chart's current home.
- Any major: renamed env vars and server-side apply leftovers can survive the upgrade (#1416, #1428). Compare the live object with the render after merge.
