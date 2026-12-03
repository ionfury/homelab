---
paths:
  - "infrastructure/**"
  - ".taskfiles/terragrunt/**"
  - "kubernetes/clusters/*/.cluster-vars.env"
---

# Infrastructure

Terragrunt runs only through `task tg:*`; raw `terragrunt`, `tofu` and `terraform` are denied. The owner runs every `task tg:apply-*`.

## Layout

- Units (`infrastructure/units/`) are thin wiring: dependencies and pass-through values, no logic or conditionals.
- The config module (`infrastructure/modules/config/`) holds all logic: per-cluster settings, feature detection, storage sizing. It reads Talos, Kubernetes and Cilium versions from `kubernetes/platform/versions.env`.
- Stacks: `global` (persistent: Velero buckets, mesh and ingress PKI, IAM, the `lldap-secrets` and `authelia-secrets` units) and the cluster stacks `live`, `dev` and `integration`. Integration is gone; its stack is a leftover.
- Unit order in a cluster stack: config → unifi → talos → bootstrap and aws-set-params.
- Query the inventory with `hcl2json < infrastructure/inventory.hcl | jq '.locals[0].hosts'`.

## Touchpoints

- Changing `modules/config/main.tf` means updating `modules/config/tests/*.tftest.hcl` (#149, #252), and `variables.tf`/`outputs.tf` when the interface changes.
- Changing the cluster-vars template means regenerating and committing `kubernetes/clusters/<cluster>/.cluster-vars.env` with the same key set (#75, #76, #85).
- Pinning a bootstrap chart needs the version wired through the config module outputs and `modules/bootstrap/variables.tf` (#2126→#2127).
- Run `task tg:gen-<stack>` after editing a stack or unit.

## Gotchas

- Never destroy the `global` stack or include it in routine refreshes. Apply `global` before any cluster: the mesh CA comes from it.
- Adding a machine: edit `inventory.hcl`, run `task tg:plan-live`, and hand the plan to the owner. Never guess MACs, IPs or disk paths.
- Control-plane-only Talos config must not leak to workers (#404).
- Changing Talos extensions or kernel args changes the image-factory schematic ID, which fires `null_resource.talos_upgrade_trigger` (`infrastructure/modules/talos/health.tf`, talos unit); so does a `talos_version` change applied before tuppr has upgraded the nodes. The trigger upgrades and reboots nodes through `talosctl`, outside tuppr's drain and health gates. Call out every `talos_upgrade_trigger` change in a `tg:plan` summary. Whether to keep the trigger is #2132.
- A second `task tg:plan-<stack>` right after an apply must show no diff (#2124).
- OpenTofu tests use `command = plan` and assert on outputs. The OpenTofu version is pinned in `.opentofu-version`.
- For `aws` commands outside `task`, set `AWS_PROFILE=terragrunt AWS_REGION=us-east-2` and check `aws sts get-caller-identity`. The `tg` tasks set both.

## Verify

`task tg:fmt`, then `task tg:test-<module>`, then `task tg:validate-<stack>`, then `task tg:plan-<stack>` for the owner to review.

New cluster stack: copy a cluster stack, set `name`, `features` and `storage_provisioning`, add hosts to `inventory.hcl` and networking to `networking.hcl`, add cluster logic to `modules/config/main.tf`, then `task tg:gen-<name> && task tg:validate-<name>`.
