---
paths:
  - "kubernetes/platform/**"
---

# Platform

## New platform Helm release: touchpoints

These change together: `helm-charts.yaml`, `charts/<release>.yaml`, the configMapGenerator in `kustomization.yaml`, the version in `versions.env`, and usually `config.yaml` plus `config/<release>/kustomization.yaml` and `namespaces.yaml`. A new namespace also needs an input in `config/network-policy/baselines/intra-namespace-per-namespace.yaml`. Sometimes `.github/renovate.json5`, and `infrastructure/modules/config/main.tf` when bootstrap or features change.

A `values key not found` error means the values file is missing from the configMapGenerator. `namespace not found` means the namespace is missing from `namespaces.yaml`.

`task k8s:validate` checks PodSecurity for every templated chart pod and network policy coverage for every platform namespace.

## Gotchas

- Platform or cluster? Anything only `live` needs belongs under `kubernetes/clusters/live/` (#1184→#1185 moved external-dns).
- Every config Kustomization in `config.yaml` needs `dependsOn` on the HelmRelease that provides each CRD kind it uses, plus any config Kustomization it reads from. Without it Flux applies in parallel and the CRDs race (#181→#182, #192). Find the provider with `kubectl --context live get crd <name> -o jsonpath='{.metadata.labels}'`. Adding a canary or PrometheusRule adds `canary-checker` or `kube-prometheus-stack`.
- Bootstrap ordering: a `wait` on a config Kustomization blocks its health checks (#1087→#1092).
- PriorityClass names must not start with `system-`. Use `infrastructure-critical`, `platform` or `application` (#333).
- Chart keys: read the chart's `values.yaml` at the pinned version. Plural keys, ServiceMonitor casing and `cpu: null` limits have each broken a release (#398, #423, #360).
- cert-manager direct CA injection from a secret needs `cert-manager.io/allow-direct-injection: "true"` as an annotation on that secret, not a label (#1370→#1371→#1374).
- Check `apiVersion` against the CRD version actually installed; pluto only covers Kubernetes-native APIs (#196, #1076, #1089, #1091).
- `.static-provider.yaml` supplies `inputs.provider.namespace` for local ResourceSet expansion.
- The ResourceSet sets `type: oci` on the HelmRepository when the URL starts with `oci://`.

## References

- Tuppr upgrade CRs and trigger: `kubernetes/platform/references/tuppr.md`.
- SSM parameters needed to bootstrap a cluster: `kubernetes/platform/references/bootstrap-secrets.md`.
- Mesh PKI and its verify commands: `kubernetes/platform/references/istio-pki.md`. The mesh CA comes from the `global` stack, so `global` is applied before any cluster.
