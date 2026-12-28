---
Status: accepted
---

# Cilium is the only network policy layer, and Istio runs only the gateways

Istio Ambient is retired: pods leave the mesh, ztunnel and istio-cni are removed, and Istio stays only as the implementation of the ingress gateways (ADR 0013). Ambient tunnels pod traffic over a single port, so Cilium's port rules (ADR 0016) cannot see the real destination port, and keeping both means maintaining two policy models. Cilium covers egress, UDP and workloads outside the mesh, which ztunnel does not, and the WAF, external authorization, rate limiting and tracing all run on the gateways without Ambient.

## Considered Options

- Istio as the only policy layer: ztunnel enforces at the receiving mesh pod only, so egress, UDP and non-mesh workloads would still need Cilium policy.
- Both layers, with Cilium selecting the source namespace and Istio AuthorizationPolicy selecting the port: closes the visibility gap but makes two policy models permanent.

## Consequences

- Workload identity from mesh certificates is given up. No policy used it.
- Traffic between nodes is no longer encrypted by the mesh. This is accepted on the dedicated node network until Cilium WireGuard has been measured against Longhorn replication.
- The mesh CA and istio-csr (ADR 0020) remain, serving only the gateways and istiod.
