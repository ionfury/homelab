---
paths:
  - "kubernetes/platform/config/monitoring/**"
  - "kubernetes/platform/config/canary-checker/**"
  - "kubernetes/platform/config/kromgo/**"
  - "kubernetes/platform/config/flux-notifications/**"
  - "kubernetes/platform/charts/kube-prometheus-stack.yaml"
  - "kubernetes/platform/charts/grafana.yaml"
  - "kubernetes/**/*alerts*.yaml"
  - "kubernetes/**/*rules*.yaml"
  - "kubernetes/**/*canary*.yaml"
  - "kubernetes/**/*dashboard*.yaml"
  - "kubernetes/**/*monitor*.yaml"
  - "kubernetes/**/silences/**"
---

# Observability

## Touchpoints

- Alerts: `kubernetes/platform/config/monitoring/<component>-alerts.yaml` plus its kustomization, or a `prometheus-rules.yaml` next to the subsystem or app. A config Kustomization that gains one needs `dependsOn: kube-prometheus-stack`.
- Log alerts: Loki's ruler loads LogQL rule files from ConfigMaps labelled `loki_rule` in `monitoring` and sends alerts to Alertmanager. `task k8s:validate` does not parse LogQL, so run each expression against live Loki before merging.
- Canaries: `canary.yaml` in the app folder, or `kubernetes/platform/config/canary-checker/platform-health.yaml`. Adds `canary-checker` to `dependsOn`.
- Dashboards: a spec in `config/monitoring/dashboards/<uid>.spec.yaml`, built to `<uid>.json` and loaded by a `configMapGenerator` labelled `grafana_dashboard: "true"` in `config/monitoring/kustomization.yaml`. App dashboards live in the app's own folder instead, such as `kubernetes/clusters/live/config/media/dashboards/`, with the generator in that folder's kustomization and folder `Apps`. Use the `dashboarding` skill. Older dashboards are hand-written ConfigMaps (`*-dashboard.yaml`); move one to a spec when redesigning it.
- Status badges: `kubernetes/platform/config/kromgo/`.
- Alertmanager and Discord: `kubernetes/platform/charts/kube-prometheus-stack.yaml`, `config/monitoring/alertmanager-config.yaml`, `config/flux-notifications/`.

## Gotchas

- Prometheus selects every PrometheusRule, ServiceMonitor and PodMonitor (`*SelectorNilUsesHelmValues: false`), so no `release` label is needed. `task k8s:validate` runs promtool over every rule.
- Check every metric name and label against a live query before writing an expression. Wrong names, wrong label case and missing hardware guards caused #264, #408, #489, #1522.
- Routing: `InfoInhibitor` goes to null, `Watchdog` to the healthchecks.io heartbeat, everything else to Discord. Zero firing alerts is the baseline.
- Severity sets `for`: `critical` 2m-5m (service down, data at risk), `warning` 5m-15m (degraded), `info` 10m-30m (inhibited by `InfoInhibitor`). Use `for: 0m` only for instant failures such as SMART, 5m by default and for absence checks, 10m-15m for flapping error rates and latency.
- A false positive is fixed by `for`, aggregation or the expression first. A Silence is the last resort; it is narrow and its reason goes in the commit body.
- The owner's Mac runs `.claude/scripts/alert-poller.sh` every 5 minutes (`task claude:poller-install`). It opens an incident and runs one diagnosis for any alert that is unsilenced, uninhibited and firing for 30 minutes, so a noisy alert costs a diagnosis run until it is fixed or silenced. Silence CRs live in `kubernetes/clusters/<cluster>/config/silences/<name>.yaml`, listed in `silences/kustomization.yaml` and reachable from `config/kustomization.yaml`; live has none yet and `kubernetes/clusters/dev/config/silences/` is the example. Match on `alertname` plus the narrowest label that names the noisy target.
- Canary Kubernetes checks use a CEL `test.expr`, not `ready: true`, which penalises restart history. `CanaryCheckFailure` covers every canary, so no per-canary alert is needed. Check names must be unique across the repo (#937).
- Quote PodMonitor numeric ports (`"15020"`).
- A chart's own ServiceMonitor can duplicate a custom one (#454).
- Dashboards: `"id": null` and datasource uid `prometheus`, never `${datasource}`. Grafana has no persistence, so a dashboard pushed through the API is lost on restart. `.claude/scripts/check-dashboard.sh --context live <json>` runs every query and is red for a metric Prometheus no longer has, even behind `or vector(0)`.
- Prometheus `retentionSize` comes from `prometheus_retention` in `infrastructure/modules/config/main.tf` and must stay below the Prometheus PVC size set there (#1180, #2125).

## Querying

Prometheus and Alertmanager sit behind oauth2-proxy, so their hostnames do not work for API calls. Use `.claude/scripts/promql.sh --context live`, which opens its own port-forward; the Prometheus image has no `wget` or `curl` for `kubectl exec`. Loki has no route and its gateway runs 0 replicas: port-forward `svc/loki-headless 3100`. Kubernetes events are under `job="loki.source.kubernetes_events"`.
