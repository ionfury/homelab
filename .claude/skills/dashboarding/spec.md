# Dashboard spec

One YAML file per dashboard, `<path>/dashboards/<uid>.spec.yaml`, where `path` defaults to `kubernetes/platform/config/monitoring`. `build.py` turns it into Grafana JSON and `mock.sh` into an HTML mock. Keys that are not listed here are ignored by both, so a new display need means a new key in `build.py` and `kit.html` together.

`kubernetes/platform/config/monitoring/dashboards/platform-home.spec.yaml` is the reference.

## Dashboard

| Key | Meaning |
|---|---|
| `uid`, `title` | Grafana uid and title. The uid is the URL; keep it stable. |
| `configmap`, `folder` | ConfigMap name and `grafana_folder` annotation, used when wiring the kustomization. |
| `path`, `namespace` | Where an app dashboard lives: the kustomization folder that gets the spec, the JSON and the `configMapGenerator` entry, and the ConfigMap's namespace. Default `kubernetes/platform/config/monitoring` and `monitoring`. App dashboards set the app's folder, such as `kubernetes/clusters/live/config/media` and `media`. |
| `tags`, `time`, `refresh` | Tags, default range (`7d`, `24h`), refresh (`1m`). |
| `links: dashboards` | Adds the dashboards dropdown. |
| `link_tags` | List of tags. The dropdown lists only dashboards that carry all of them, such as `[domain]` for the domain dashboards. Default: every dashboard. |
| `constants` | `name: { value, label }`. Hidden constant variables, used as `$name` in queries. A value may hold `${var}` from `kubernetes/platform/versions.env`, such as `${talos_version}`; Flux substitutes it at deploy, and `mock.py` and `check-dashboard.sh` resolve it from the file. `${` anywhere else is rejected. |
| `variables` | `name: { query, label }`. Query variables with an All option (`.*`), used as `$name` in queries so alerts can deep-link with `?var-name=`. `query` is a Grafana Prometheus variable query such as `label_values(metric, label)`. The mock renders every variable as All. |
| `brief` | List of questions the dashboard answers. Shown in the mock only. |
| `option` | Tab name when several specs are mocked together. Mock only. |
| `annotations` | List of `{ name, query, title, text, color, panels }`. Event markers from a Loki query; `title` and `text` take `{{label}}`, `panels` is a list of panel titles and defaults to all. Not drawn in the mock. |
| `panels` | List of panels and rows, below. |

## Panels

A row is `{ row: <title>, y: <row> }`. A panel:

| Key | Meaning |
|---|---|
| `title`, `description` | Header and hover text. Omit `title` for a strip with no header. |
| `type` | `stat`, `timeseries`, `bargauge`, `table`, `state-timeline`, `geomap`. |
| `grid` | `[x, y, w, h]` on the 24-column grid; `build.py` rejects overlaps and overflow. |
| `query` + `legend` | One query, or `queries:` a list of `{ expr, legend, unit, color, axis: right, thresholds, base }`. |
| `unit`, `decimals`, `min`, `max`, `noValue` | `max: auto` lets a bar gauge scale to its largest value. `noValue` is shown when a query returns nothing, such as `"0"` for a TraceQL count with no matches. Grafana units: `percent`, `reqps`, `watt`, `celsius`, `currencyUSD`, `ms`, `s`, `short`, `suffix: h`. |
| `thresholds` | `[[colour, from], ...]` above the base. |
| `base` | Colour below the first threshold. Defaults to green when the panel or query has thresholds, and to the house neutral for the type when it has none. An inverted scale sets `base: red` and ends its thresholds on green. |
| `link` | `{ title, url }` drill-down to another dashboard (`/d/<uid>`). |
| `text`, `size` | Stat only: `value`, `name` or `value_and_name`, and a fixed value font size. |
| `names` | Bar gauge only: `left` (default) or `top`. |
| `columns`, `colors` | Table only: `{ label: Header }` in order, and `{ label: { value: colour } }`. `Value` as a label shows the query's value in the panel's unit. |
| `mappings` | `{ value: text }`. Shows text in place of a value, such as `{0: Ready, 1: Not ready}`. |
| `join` | Table only: one row per value of this label. Each of `queries:` is a column after the `columns` labels, with `column` (header), `unit`, `decimals`, `thresholds` and `base`. Every query must aggregate `by (<join>)`. |
| `datasource` | `loki` to run the panel's queries as LogQL against Loki over the dashboard range; `tempo` to run them as TraceQL against Tempo; omitted means Prometheus. |
| `range` | A shorter window for this panel than the dashboard's, such as `1h`. Grafana's time badge is hidden, so say the window in the title. Use it for TraceQL tiles, where the window cannot go in the query. |
| `rename` | `[regex, replacement]`, or a list of them applied in turn, on series names, such as `['^(?:\{name=")?([a-z0-9-]+)[.:].*$', '$1']` to cut a span name to its service. |
| `limit` | Tempo tables only: how many traces to fetch. Tempo returns matches, not the top ones, so a sorted table needs a limit above the matches it expects. Default 20. |
| `cloudwatch` | A query key in place of `expr`: AWS billing `EstimatedCharges` in USD from the `cloudwatch` datasource. `{ dimensions: { ServiceName: "*" } }` splits it by service; `{}` is the account total. |
| `reduce`, `reducer`, `math`, `hide` | Query keys for Grafana expressions across datasources: `reduce: B` with `reducer: max`, or `math: $C + $D`. `hide: true` keeps an input off the panel. Refs are `A`, `B`, ... in query order. The mock shows no data for a panel that uses these or `cloudwatch`. |
| `calc` | Stat and bar gauge only: the reducer over the range, such as `max`. Default `lastNotNull`. |
| `sort` | Table only: the field to sort on, descending. |
| `rewrite` | Table only: `{ field: [regex, replacement] }`. Rewrites a column's values for display, such as a URL to its path. |
| `coords` | Geomap only: `[latitude, longitude]` label names, such as the geoip structured metadata Alloy adds to access logs. Each log line becomes a point on a heat layer and a marker. |
| `lookup` | Geomap only, instead of `coords`: the label holding an ISO 3166 country code. Each series becomes a circle at that country's centroid from Grafana's `countries` gazetteer, sized by value. |

Stat, bar gauge, table and geomap queries run instant; timeseries and state-timeline run over the range. Use `$__rate_interval` in `rate()`.

## Tempo panels

- Metrics: stat and bar gauge run TraceQL metrics instant over the panel's range, and timeseries runs them over the dashboard range. Tempo returns durations in seconds, so use `unit: s` and set thresholds in seconds.
- Tempo names every series after its labels and sets the frame's refId to that name, so `legend`, and per-query `color` and `unit`, do not reach Grafana. A `by (name)` series is the span name, a quantile without `by` is its quantile such as `0.95`, and a count without `by` is `count_over_time`. Use `rename` to label them, and make queries that would share a name into one query with `by`.
- Tables use `tableType: spans`. Grafana matches columns by display name: `Start time`, `Trace Name`, `Duration` (ns), `Span ID` (it links to the trace) and each attribute the query filters on or selects, by its key. Use those in `columns`, `sort`, `rewrite` and `colors`.
- Envoy records `http.status_code` as a string. Match it with `=~"5.."`. It shows as a column when the query filters on it; naming it in `select()` returned nil.
- `topk` works in instant queries only. In a range query it is applied per step, so every series still comes back.
- Variables work in TraceQL as `$name`, such as `name=~"$app[.:].*"`.

## House style

- The dashboard judges health. Green is healthy, orange is degraded, red is broken. Grey or neutral is only for values with no bounds to judge: trends, sizes, inventories.
- A status tile counts bad things, so 0 is green.
- A table judges each row where it can: a status column with a green, orange or red value, such as On target or Behind, Passed or Failed.
- Anything over a threshold is named somewhere on the page: the alert, the volume, the node.
- Trends share one range and sit side by side. Single numbers have no sparkline.
- No gauges. Stat for a number, bar gauge for a comparison by name, timeseries for change, state-timeline for health over time, table for lists.
- Agree with the alerts: use the alert's debounced condition (`ALERTS{alertname=...}`) rather than a raw info metric that flaps.
- Status tiles first, then what needs attention by name, then trends, then capacity.
