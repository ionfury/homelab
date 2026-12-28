#!/usr/bin/env python3
import argparse
import json
import sys

import yaml

DS = {"type": "prometheus", "uid": "prometheus"}
LOKI = {"type": "loki", "uid": "loki"}
TEMPO = {"type": "tempo", "uid": "tempo"}
CLOUDWATCH = {"type": "cloudwatch", "uid": "cloudwatch"}
EXPRESSION = {"type": "__expr__", "uid": "__expr__"}
MIXED = {"type": "datasource", "uid": "-- Mixed --"}
OK = {
    "stat": "text",
    "bargauge": "#8e8e9e",
    "state-timeline": "#2c3235",
    "table": "text",
    "timeseries": "#5794f2",
    "geomap": "#5794f2",
}
REDUCE = {"calcs": ["lastNotNull"], "fields": "", "values": False}
INSTANT = {"stat", "bargauge", "table", "geomap"}
TABLE = {"table", "geomap"}


def steps(base, thresholds):
    out = [{"color": base, "value": None}]
    out += [{"color": color, "value": value} for color, value in thresholds or []]
    return {"mode": "absolute", "steps": out}


def queries(panel):
    if "query" in panel:
        return [{"expr": panel["query"], "legend": panel.get("legend", "")}]
    return panel.get("queries", [])


def renames(panel):
    rename = panel.get("rename", [])
    return [rename] if rename and isinstance(rename[0], str) else rename


def mixed(panel):
    return any("cloudwatch" in q or "math" in q or "reduce" in q for q in queries(panel))


def cloudwatch_target(query):
    cloudwatch = query["cloudwatch"]
    return {
        "datasource": CLOUDWATCH,
        "queryMode": "Metrics",
        "metricQueryType": 0,
        "metricEditorMode": 0,
        "region": "us-east-1",
        "namespace": "AWS/Billing",
        "metricName": "EstimatedCharges",
        "dimensions": {"Currency": "USD", **cloudwatch.get("dimensions", {})},
        "statistic": "Maximum",
        "period": "21600",
        "matchExact": True,
        "id": "",
    }


def datasource(panel):
    if mixed(panel):
        return MIXED
    return {"loki": LOKI, "tempo": TEMPO}.get(panel.get("datasource"), DS)


def targets(panel):
    out = []
    for index, query in enumerate(queries(panel)):
        hidden = {"hide": True} if query.get("hide") else {}
        if "cloudwatch" in query:
            out.append({**cloudwatch_target(query), "refId": chr(65 + index), **hidden})
            continue
        if "reduce" in query:
            out.append({"datasource": EXPRESSION, "type": "reduce", "expression": query["reduce"], "reducer": query.get("reducer", "last"), "refId": chr(65 + index), **hidden})
            continue
        if "math" in query:
            out.append({"datasource": EXPRESSION, "type": "math", "expression": query["math"], "refId": chr(65 + index), **hidden})
            continue
        if panel.get("datasource") == "loki":
            out.append({"datasource": LOKI, "expr": query["expr"], "queryType": "range", "editorMode": "code", "refId": chr(65 + index)})
            continue
        if panel.get("datasource") == "tempo":
            target = {"datasource": TEMPO, "queryType": "traceql", "query": query["expr"], "refId": chr(65 + index)}
            if panel["type"] == "table":
                target.update(tableType="spans", limit=panel.get("limit", 20), spss=1)
            else:
                target["metricsQueryType"] = "instant" if panel["type"] in INSTANT else "range"
            out.append(target)
            continue
        target = {
            "datasource": DS,
            "expr": query["expr"],
            "legendFormat": query.get("legend", ""),
            "refId": chr(65 + index),
            **hidden,
        }
        if panel["type"] in INSTANT:
            target.update(instant=True, range=False)
        if panel["type"] in TABLE:
            target["format"] = "table"
        out.append(target)
    return out


def defaults(panel):
    kind = panel["type"]
    result = {
        "color": {"mode": "thresholds"},
        "thresholds": steps(panel.get("base", "green" if panel.get("thresholds") else OK[kind]), panel.get("thresholds")),
        "unit": panel.get("unit", "short"),
    }
    for key in ("decimals", "min", "max", "noValue"):
        if key in panel:
            result[key] = panel[key]
    if "mappings" in panel:
        options = {str(k): {"text": v} for k, v in panel["mappings"].items()}
        result["mappings"] = [{"type": "value", "options": options}]
    if "link" in panel:
        result["links"] = [{"title": panel["link"]["title"], "url": panel["link"]["url"]}]
    return result


def query_overrides(panel):
    out = []
    for index, query in enumerate(queries(panel)):
        props = []
        if "color" in query:
            props.append({"id": "color", "value": {"mode": "fixed", "fixedColor": query["color"]}})
        if "unit" in query:
            props.append({"id": "unit", "value": query["unit"]})
        if query.get("axis") == "right":
            props.append({"id": "custom.axisPlacement", "value": "right"})
        if "thresholds" in query:
            base = query.get("base", panel.get("base", "green"))
            props.append({"id": "thresholds", "value": steps(base, query["thresholds"])})
        if props:
            out.append({"matcher": {"id": "byFrameRefID", "options": chr(65 + index)}, "properties": props})
    return out


def reduce_options(panel):
    return {**REDUCE, "calcs": [panel["calc"]]} if "calc" in panel else REDUCE


def stat(panel, fc):
    options = {
        "colorMode": "value",
        "graphMode": "none",
        "justifyMode": "center",
        "textMode": panel.get("text", "value"),
        "orientation": "auto",
        "wideLayout": True,
        "showPercentChange": False,
        "reduceOptions": reduce_options(panel),
    }
    if "size" in panel:
        options["text"] = {"valueSize": panel["size"]}
    return options


def timeseries(panel, fc):
    single = queries(panel)
    if len(single) == 1 and "color" not in single[0] and "{{" not in single[0].get("legend", ""):
        fc["color"] = {"mode": "fixed", "fixedColor": OK["timeseries"]}
    else:
        fc["color"] = {"mode": "palette-classic"}
    fc["custom"] = {
        "drawStyle": "line",
        "lineWidth": 1,
        "fillOpacity": 10,
        "gradientMode": "opacity",
        "showPoints": "never",
        "spanNulls": True,
        "axisBorderShow": False,
    }
    return {
        "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True, "calcs": ["lastNotNull"]},
        "tooltip": {"mode": "multi", "sort": "desc"},
    }


def bargauge(panel, fc):
    fc.setdefault("min", 0)
    fc.setdefault("max", 100)
    if fc["max"] == "auto":
        del fc["max"]
    return {
        "displayMode": "basic",
        "orientation": "horizontal",
        "valueMode": "color",
        "namePlacement": panel.get("names", "left"),
        "showUnfilled": True,
        "sizing": "manual",
        "minVizHeight": 16,
        "maxVizHeight": 24,
        "reduceOptions": reduce_options(panel),
    }


def table(panel, fc):
    if "join" in panel:
        fc["custom"] = {"minWidth": 70}
    return {"showHeader": True, "cellHeight": "sm", "footer": {"show": False, "reducer": ["sum"], "fields": ""}}


def state_timeline(panel, fc):
    fc["custom"] = {"fillOpacity": 85, "lineWidth": 0}
    return {
        "mergeValues": True,
        "showValue": "never",
        "alignValue": "left",
        "rowHeight": 0.8,
        "legend": {"showLegend": False, "displayMode": "list", "placement": "bottom"},
        "tooltip": {"mode": "single", "sort": "none"},
    }


def geomap(panel, fc):
    view = {
        "view": {"id": "coords", "lat": 25, "lon": 10, "zoom": 1.5, "allLayers": True},
        "basemap": {"type": "default", "name": "Basemap"},
        "controls": {"showZoom": True, "mouseWheelZoom": False, "showAttribution": True},
        "tooltip": {"mode": "details"},
    }
    if "coords" in panel:
        lat, lon = panel["coords"]
        location = {"mode": "coords", "latitude": lat, "longitude": lon}
        return {**view, "layers": [
            {
                "type": "heatmap",
                "name": "Density",
                "location": location,
                "config": {"weight": {"fixed": 1, "min": 0, "max": 1}, "radius": 18, "blur": 22},
                "opacity": 0.5,
            },
            {
                "type": "markers",
                "name": panel.get("title") or "Markers",
                "tooltip": True,
                "location": location,
                "config": {
                    "showLegend": False,
                    "style": {
                        "size": {"fixed": 6},
                        "color": {"fixed": OK["geomap"]},
                        "opacity": 0.8,
                        "symbol": {"mode": "fixed", "fixed": "img/icons/marker/circle.svg"},
                    },
                },
            },
        ]}
    if "lookup" not in panel:
        raise SystemExit(f"{panel.get('title')}: geomap needs coords, a [latitude, longitude] label pair, or lookup, the label holding an ISO country code")
    return {
        **view,
        "layers": [{
            "type": "markers",
            "name": panel.get("title") or "Markers",
            "tooltip": True,
            "location": {"mode": "lookup", "lookup": panel["lookup"], "gazetteer": "public/gazetteer/countries.json"},
            "config": {
                "showLegend": False,
                "style": {
                    "size": {"field": "Value", "fixed": 5, "min": 4, "max": 30},
                    "color": {"fixed": OK["geomap"]},
                    "opacity": 0.5,
                    "symbol": {"mode": "fixed", "fixed": "img/icons/marker/circle.svg"},
                    "rotation": {"fixed": 0, "mode": "mod", "min": -360, "max": 360},
                    "text": {"mode": "field", "field": panel["lookup"], "fixed": ""},
                    "textConfig": {"fontSize": 11, "offsetX": 0, "offsetY": 0, "textAlign": "center", "textBaseline": "middle"},
                },
            },
        }],
    }


OPTIONS = {
    "stat": stat,
    "timeseries": timeseries,
    "bargauge": bargauge,
    "table": table,
    "state-timeline": state_timeline,
    "geomap": geomap,
}


def joined_columns(panel):
    columns = dict(panel.get("columns", {}))
    for index, query in enumerate(queries(panel)):
        columns[f"Value #{chr(65 + index)}"] = query["column"]
    return columns


def joined_overrides(panel):
    out = []
    for query in queries(panel):
        props = [
            {"id": "unit", "value": query.get("unit", panel.get("unit", "short"))},
            {"id": "thresholds", "value": steps(query.get("base", OK["table"]), query.get("thresholds"))},
            {"id": "custom.cellOptions", "value": {"type": "color-text"}},
        ]
        if "decimals" in query:
            props.append({"id": "decimals", "value": query["decimals"]})
        out.append({"matcher": {"id": "byName", "options": query["column"]}, "properties": props})
    return out


def table_extras(panel):
    joined = "join" in panel
    columns = joined_columns(panel) if joined else panel.get("columns", {})
    transformations = [{
        "id": "organize",
        "options": {
            "includeByName": {name: True for name in columns},
            "indexByName": {name: i for i, name in enumerate(columns)},
            "renameByName": columns,
        },
    }]
    if joined:
        transformations.insert(0, {"id": "joinByField", "options": {"byField": panel["join"], "mode": "outer"}})
        transformations.append({"id": "sortBy", "options": {"sort": [{"field": columns[panel["join"]]}]}})
    overrides = joined_overrides(panel) if joined else []
    for column, (pattern, replacement) in panel.get("rewrite", {}).items():
        overrides.append({
            "matcher": {"id": "byName", "options": columns.get(column, column)},
            "properties": [{"id": "mappings", "value": [{"type": "regex", "options": {"pattern": pattern, "result": {"text": replacement}}}]}],
        })
    if "sort" in panel:
        transformations.append({"id": "sortBy", "options": {"sort": [{"field": columns.get(panel["sort"], panel["sort"]), "desc": True}]}})
    for column, colours in panel.get("colors", {}).items():
        options = {value: {"color": colour, "text": value} for value, colour in colours.items()}
        overrides.append({
            "matcher": {"id": "byName", "options": columns.get(column, column)},
            "properties": [
                {"id": "custom.cellOptions", "value": {"type": "color-text"}},
                {"id": "mappings", "value": [{"type": "value", "options": options}]},
            ],
        })
    return transformations, overrides


def build_panel(panel, panel_id):
    if "row" in panel:
        return {
            "type": "row",
            "id": panel_id,
            "title": panel["row"],
            "collapsed": False,
            "gridPos": {"h": 1, "w": 24, "x": 0, "y": panel["y"]},
            "panels": [],
        }
    x, y, w, h = panel["grid"]
    fc = defaults(panel)
    options = OPTIONS[panel["type"]](panel, fc)
    overrides = [] if "join" in panel else query_overrides(panel)
    result = {
        "type": panel["type"],
        "id": panel_id,
        "title": panel.get("title", ""),
        "description": panel.get("description", ""),
        "datasource": datasource(panel),
        "gridPos": {"h": h, "w": w, "x": x, "y": y},
        "fieldConfig": {"defaults": fc, "overrides": overrides},
        "options": options,
        "targets": targets(panel),
    }
    if "range" in panel:
        result["timeFrom"] = panel["range"]
        result["hideTimeOverride"] = True
    if panel["type"] == "table":
        transformations, extra = table_extras(panel)
        result["transformations"] = transformations
        result["fieldConfig"]["overrides"] += extra
    for pattern, replacement in renames(panel):
        result.setdefault("transformations", []).append({"id": "renameByRegex", "options": {"regex": pattern, "renamePattern": replacement}})
    if panel["type"] == "geomap" and "coords" in panel:
        result["transformations"] = [
            {"id": "extractFields", "options": {"source": "labels", "keepLabels": True}},
            {"id": "convertFieldType", "options": {"conversions": [
                {"targetField": field, "destinationType": "number"} for field in panel["coords"]
            ]}},
        ]
    elif panel["type"] == "geomap":
        result["transformations"] = [
            {"id": "labelsToFields", "options": {"mode": "columns"}},
            {"id": "merge", "options": {}},
        ]
    return result


def build_annotation(annotation, panel_ids):
    result = {
        "name": annotation["name"],
        "datasource": {"type": "loki", "uid": "loki"},
        "enable": True,
        "iconColor": annotation.get("color", OK["timeseries"]),
        "expr": annotation["query"],
        "titleFormat": annotation.get("title", annotation["name"]),
        "textFormat": annotation.get("text", ""),
    }
    if "panels" in annotation:
        unknown = [title for title in annotation["panels"] if title not in panel_ids]
        if unknown:
            raise SystemExit(f"annotation {annotation['name']}: no panel titled {unknown}")
        result["filter"] = {"exclude": False, "ids": [panel_ids[title] for title in annotation["panels"]]}
    return result


def check_grid(panels):
    errors = []
    taken = {}
    for panel in panels:
        if "row" in panel:
            cells = [(x, panel["y"]) for x in range(24)]
            name = f"row {panel['row']}"
        else:
            x, y, w, h = panel["grid"]
            name = panel.get("title") or f"untitled at {x},{y}"
            if x < 0 or w < 1 or x + w > 24:
                errors.append(f"{name}: grid {panel['grid']} leaves the 24 columns")
            cells = [(cx, cy) for cx in range(x, x + w) for cy in range(y, y + h)]
        for cell in cells:
            if cell in taken:
                errors.append(f"{name} overlaps {taken[cell]} at column {cell[0]}, row {cell[1]}")
                break
            taken[cell] = name
    return errors


def build(spec):
    errors = check_grid(spec["panels"])
    for panel in spec["panels"]:
        if "row" not in panel and panel.get("type") not in OPTIONS:
            errors.append(f"{panel.get('title')}: type {panel.get('type')} is not one of {sorted(OPTIONS)}")
    if errors:
        raise SystemExit("\n".join(errors))
    links = []
    if spec.get("links") == "dashboards":
        links.append({
            "asDropdown": True, "icon": "external link", "includeVars": False, "keepTime": True,
            "tags": spec.get("link_tags", []), "targetBlank": False, "title": "Dashboards",
            "type": "dashboards", "url": "",
        })
    constants = [
        {
            "name": name, "type": "constant", "hide": 2, "label": value.get("label", name),
            "query": value["value"], "current": {"text": value["value"], "value": value["value"]},
        }
        for name, value in (spec.get("constants") or {}).items()
    ]
    panel_ids = {p["title"]: i + 1 for i, p in enumerate(spec["panels"]) if "title" in p}
    annotations = [build_annotation(a, panel_ids) for a in spec.get("annotations", [])]
    variables = [
        {
            "name": name, "type": "query", "label": value.get("label", name), "datasource": DS,
            "query": {"qryType": 1, "query": value["query"], "refId": "PrometheusVariableQueryEditor-VariableQuery"},
            "definition": value["query"], "refresh": 2, "sort": 1, "hide": 0,
            "includeAll": True, "allValue": ".*", "multi": False,
            "current": {"selected": True, "text": "All", "value": "$__all"},
            "options": [], "regex": "",
        }
        for name, value in (spec.get("variables") or {}).items()
    ]
    dashboard = {
        "annotations": {"list": annotations},
        "editable": True,
        "fiscalYearStartMonth": 0,
        "graphTooltip": 1,
        "id": None,
        "uid": spec["uid"],
        "title": spec["title"],
        "tags": spec.get("tags", []),
        "links": links,
        "panels": [build_panel(p, i + 1) for i, p in enumerate(spec["panels"])],
        "refresh": spec.get("refresh", "1m"),
        "schemaVersion": 39,
        "templating": {"list": variables + constants},
        "time": {"from": f"now-{spec.get('time', '24h')}", "to": "now"},
        "timepicker": {},
        "timezone": "",
        "version": 1,
    }
    text = json.dumps(dashboard, indent=2, ensure_ascii=False) + "\n"
    scrubbed = text
    for value in (spec.get("constants") or {}).values():
        scrubbed = scrubbed.replace(json.dumps(str(value["value"]))[1:-1], "")
    if "${" in scrubbed:
        raise SystemExit("output contains '${' outside a constant value; Flux postBuild substitution rewrites it, so escape it as '$${' or drop the braces")
    return text


def main():
    parser = argparse.ArgumentParser(description="Build Grafana dashboard JSON from a dashboard spec.")
    parser.add_argument("spec")
    parser.add_argument("out")
    parser.add_argument("--check", action="store_true", help="exit 1 when out differs from what spec builds")
    args = parser.parse_args()
    with open(args.spec, encoding="utf-8") as handle:
        text = build(yaml.safe_load(handle))
    if args.check:
        try:
            with open(args.out, encoding="utf-8") as handle:
                current = handle.read()
        except FileNotFoundError:
            current = ""
        if current != text:
            print(f"{args.out} is stale; run build.py {args.spec} {args.out}", file=sys.stderr)
            sys.exit(1)
        return
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(text)


if __name__ == "__main__":
    main()
