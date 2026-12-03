---
name: prometheus
description: Query Prometheus API for cluster metrics, alerts, and observability data. Use when investigating cluster health, performance issues, resource utilization, or alert status. Triggers on questions like "what's the CPU usage", "show me firing alerts", "check memory pressure", "query prometheus for", or any PromQL-related requests.
user-invocable: false
---

# Prometheus Querying

## Setup

Prometheus and Alertmanager are behind **OAuth2 Proxy** on the internal gateway. DNS URLs (`https://prometheus.internal.tomnowak.work`) redirect to an OAuth login page and **cannot be used for API queries via curl**.

### Access Methods

**Option 1: kubectl exec (quick, no setup)**

```bash
# Query Prometheus API directly inside the pod
kubectl --context <cluster> exec -n monitoring prometheus-kube-prometheus-stack-0 -c prometheus -- \
  wget -qO- 'http://localhost:9090/api/v1/query?query=up' | jq '.data.result'

# Query Alertmanager API
kubectl --context <cluster> exec -n monitoring alertmanager-kube-prometheus-stack-0 -c alertmanager -- \
  wget -qO- 'http://localhost:9093/api/v2/alerts' | jq .
```

**Option 2: Port-forward (for scripts and repeated queries)**

```bash
kubectl --context <cluster> port-forward -n monitoring svc/prometheus-operated 9090:9090 &
export PROMETHEUS_URL=http://localhost:9090
```

`.claude/scripts/promql.sh` uses `PROMETHEUS_URL` when it is set and otherwise port-forwards itself for the `--context` cluster.

## Quick Queries

Use the shared script at `.claude/scripts/promql.sh`. With `--context` it opens and closes its own port-forward:

```bash
# Start port-forward first (script defaults to http://localhost:9090)
kubectl --context <cluster> port-forward -n monitoring svc/prometheus-operated 9090:9090 &

# Instant query
.claude/scripts/promql.sh --context live query 'up'

# Range query (last hour, 15s resolution)
.claude/scripts/promql.sh --context live range 'node_cpu_seconds_total' --start 1h --step 15s

# Firing alerts only
.claude/scripts/promql.sh --context live alerts --firing

# All alert rules
.claude/scripts/promql.sh --context live rules

# Find metrics by label
.claude/scripts/promql.sh --context live series '{job="node-exporter"}'

# Health check
.claude/scripts/promql.sh --context live health
```

## Common Queries

```bash
# CPU usage %
.claude/scripts/promql.sh --context live query 'avg(1 - rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100'

# Memory usage %
.claude/scripts/promql.sh --context live query '(1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes)) * 100'

# Problem pods
.claude/scripts/promql.sh --context live query 'kube_pod_status_phase{phase!~"Running|Succeeded"} == 1'

# Container restarts (last hour)
.claude/scripts/promql.sh --context live query 'increase(kube_pod_container_status_restarts_total[1h]) > 0'

# Firing alerts
.claude/scripts/promql.sh --context live alerts --firing

# Full alert details
.claude/scripts/promql.sh --context live alerts --verbose
```

## Creating Monitoring Resources

This skill covers **querying** Prometheus. For **authoring** new monitoring resources
(PrometheusRules, ServiceMonitors, PodMonitors, AlertmanagerConfig, recording rules),
see the [monitoring-authoring skill](../monitoring-authoring/SKILL.md).

## Prometheus Details

| Property | Value |
|----------|-------|
| Namespace | `monitoring` |
| Service | `prometheus-operated:9090` |
| Retention | 14 days / 50GB |
| External label | `prometheus_source: ${cluster_name}` |
