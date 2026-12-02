---
paths:
  - "kubernetes/platform/config/longhorn/**"
  - "kubernetes/platform/charts/longhorn.yaml"
  - "kubernetes/platform/config/tuppr/**"
  - "kubernetes/platform/config/velero/**"
  - "kubernetes/platform/charts/velero.yaml"
  - "kubernetes/**/*pvc*.yaml"
  - "kubernetes/clusters/*/config/velero/**"
  - "infrastructure/modules/talos/**"
  - "infrastructure/modules/config/resources/talos/**"
---

# Storage, backups and node upgrades

StorageClass immutability and the tuppr drain policy are enforced by `manifest-guard.py` and `task k8s:validate`. Do not work around either.

## Touchpoints

- A new volume: the PVC in the app folder, its StorageClass choice, and a Velero exclusion label if it holds bulk media.
- Longhorn: `kubernetes/platform/config/longhorn/{storage-classes,recurring-jobs,prometheus-rules.yaml}`, `kubernetes/platform/charts/longhorn.yaml`.
- Velero: `schedule-default.yaml` in the cluster's velero config and the `velero.io/exclude-from-backup: "true"` PVC label (a label, not an annotation: #1020, #1023).
- Talos and Kubernetes upgrades: `talos_version` and `kubernetes_version` in `kubernetes/platform/versions.env` feed both tuppr (`config/tuppr/`) and Terragrunt. Extensions and the schematic are in `infrastructure/modules/talos/`; per-node features in `infrastructure/inventory.hcl`.

## Gotchas

- Losing Longhorn destroys every volume. Never remove or rename its input in `helm-charts.yaml`, or change anything that would make Flux uninstall it.
- Per-volume settings go on the Longhorn `Volume` object, not the StorageClass.
- StorageClass parameter values are strings, including numbers (#76, #85).
- Pods that write to a PVC as non-root need `fsGroup` (#954).
- A Longhorn upgrade can rename settings: 1.11 moved the backup target to `defaultBackupStore` (#450).
- Talos owns the node drain. Draining with RWX volumes needs the share-manager health gates already in `talos-upgrade.yaml` (#1862, #1997), and Longhorn needs snapshot headroom on each node (#1634, #1647, #1648, #1654).
- A kernel bump can break apps that touch the network stack: gluetun's firewall broke on kernel 6.18 (#425).
- After adding a GPU extension, the workload needs the runtime class (#483).
- Tuppr depends on `kubernetesTalosAPIAccess` (`os:admin`, namespace `system-upgrade`) in `talos_machine.yaml.tftpl`. Watch an upgrade with `kubectl --context live -n system-upgrade logs -l app.kubernetes.io/name=tuppr`.

## Runbooks

`docs/runbooks/resize-volume.md`, `longhorn-rwx-xfs-corruption.md` (its `xfs_repair -L` step is owner-only), `velero-disaster-recovery.md`.
