---
paths:
  - "kubernetes/platform/config/network-policy/**"
  - "kubernetes/platform/config/infrastructure-policies/**"
  - "kubernetes/platform/config/cilium/**"
  - "kubernetes/platform/config/gateway/**"
  - "kubernetes/platform/namespaces.yaml"
  - "kubernetes/**/namespace.yaml"
  - "kubernetes/**/*egress*.yaml"
  - "kubernetes/**/network-policy*.yaml"
---

# Network policy and gateways

Cilium denies by default. CCNPs in `baselines/` apply to every pod (DNS, probes, Prometheus scrape, opt-in kube-API). Traffic within a namespace is not allowed by default. Profiles in `profiles/` apply by namespace label. Platform namespaces never use profiles; each has a hand-written CNP in `platform/<namespace>.yaml`, and `task k8s:validate` fails when one is missing.

## Where labels go

- App namespaces: `network-policy.homelab/profile` and the `access.network-policy.homelab/*` labels go in the app's own `namespace.yaml` under `kubernetes/clusters/live/{apps,config}/<app>/`. The `namespaces.yaml` ResourceSet only renders `kubeApiAccess`, so labels added there for an app do nothing.
- Access labels and the ports they open: `kube-api` 6443, `postgres` 5432, `dragonfly` 6379, `garage-s3` 3900. Missing `kube-api` broke #437→#478.

## Gotchas

- Pods in the same namespace need explicit rules on both sides, egress from the caller and ingress to the receiver, by app label and pod port. `kubernetes/clusters/live/apps/immich/network-policy.yaml` is the smallest example. A CCNP cannot express "same namespace": an empty `fromEndpoints` or `toEndpoints` selector in a clusterwide policy matches every pod in every namespace.
- HBONE (TCP 15008) comes from `baselines/hbone-mesh.yaml`, which selects only namespaces labelled `istio.io/dataplane-mode=ambient`. Mesh traffic to or from any other namespace needs 15008 in its own CNP, or it is silently dropped.
- A platform CNP allows DNS to kube-dns 53 UDP and TCP, the Prometheus scrape, probes from `health` and `169.254.0.0/16`, and HBONE where needed.
- Egress rules list explicit ports. No any-port rules, no hardcoded IPs, no explicit default-deny policies.
- Egress the profile does not grant (another port, UDP, another namespace) is a CNP in `*-egress.yaml` next to the app, using `toFQDNs`, `toEntities` or `toEndpoints`. `kubernetes/clusters/live/apps/paperless/` has two.
- Cilium health-probe ports and entities have broken nodes before (#172→#221, #224-#226). So has the BGP advertisement selector (#236).
- Coraza runs on the external gateway with `failStrategy: FAIL_CLOSE` (ADR 0015): a WASM fault blocks public traffic. Rules are inlined in `config/gateway/coraza-wasm-plugin.yaml` because a WasmPlugin cannot mount volumes. Remove a false positive with `SecRuleRemoveById <id>`.
- Istio routes on SNI, so a request to the gateway IP is reset. Test an external route with `curl -kI --resolve "<host>:443:<ip>" "https://<host>/"`, taking the IP from `kubectl --context live -n istio-gateway get gateway external -o jsonpath='{.status.addresses[0].value}'`. A WAF block returns 403, for example on `?id=1'%20OR%20'1'='1`.
- `tls_issuer` defaults to `cloudflare` and can be set to `homelab-ca` per cluster in `.cluster-vars.env`.

## Escape hatch

The namespace label `network-policy.homelab/enforcement=disabled` turns enforcement off. `NetworkPolicyEnforcementDisabled` fires after 5 minutes and `NetworkPolicyEnforcementDisabledLong` after 24 hours. Setting it is a live mutation: prepare `docs/runbooks/network-policy-escape-hatch.md` for the owner.

## Verify

- Drops: `hubble observe --verdict DROPPED --namespace <ns> --since 5m`.
- Procedure: `docs/runbooks/network-policy-verification.md`.
- A pod calling a hostname served by our own gateways is checked against the gateway pod, not `world`. SSO clients need `access.network-policy.homelab/sso: "true"`; anything else needs its own rule on both sides.
