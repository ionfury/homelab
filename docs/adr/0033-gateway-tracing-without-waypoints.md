# Traces come from the ingress gateways, not from waypoint proxies

ztunnel is L4 and emits no spans, so the only L7 proxies available as trace sources are the existing internal and external Istio gateways, which export OTLP through Alloy to monolithic Tempo. No waypoint proxies are deployed for tracing: they would add an extra L7 hop and another proxy to run and upgrade in each namespace, and without applications propagating trace context they would not join service-to-service calls into the gateway's trace.

## Considered Options

- Waypoint proxies per application namespace (the original design in issue #302): traces in-mesh calls, at the cost above.
- Application instrumentation: richest traces, but per-app work that most third-party images do not support. Still possible later, since apps receive the gateway's trace context.

## Consequences

Traces cover north-south requests only: one gateway span per request, with no east-west spans.
