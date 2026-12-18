#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
RANGED = {"timeseries", "state-timeline"}
SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def prom(endpoint, params):
    url = f"{os.environ['PROMETHEUS_URL']}/api/v1/{endpoint}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            body = json.load(response)
    except urllib.error.HTTPError as err:
        body = json.load(err)
    if body.get("status") != "success":
        raise SystemExit(f"query failed: {params.get('query')}: {body.get('error')}")
    return body["data"]["result"]


def loki_lines(expr, start, end):
    params = {"query": expr, "start": f"{start}000000000", "end": f"{end}000000000", "limit": 1000, "direction": "backward"}
    url = f"{os.environ['LOKI_URL']}/loki/api/v1/query_range?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            body = json.load(response)
    except urllib.error.HTTPError as err:
        raise SystemExit(f"loki query failed: {expr}: {err.read().decode(errors='replace')}")
    return [stream["stream"] for stream in body["data"]["result"] for _ in stream["values"]]


def tempo(path, params):
    url = f"{os.environ['TEMPO_URL']}{path}?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return json.load(response)
    except urllib.error.HTTPError as err:
        raise SystemExit(f"tempo query failed: {params.get('q')}: {err.read().decode(errors='replace')}")


def tempo_labels(series):
    return {l["key"]: str(next(iter(l["value"].values()), "")) for l in series.get("labels", [])}


def renamed(panel, name):
    rename = panel.get("rename", [])
    for pattern, replacement in [rename] if rename and isinstance(rename[0], str) else rename:
        name = re.sub(pattern, re.sub(r"\$(\d)", r"\\\1", replacement), name)
    return name


def grafana_name(labels):
    named = {k: v for k, v in labels.items() if k != "__name__"}
    if not named:
        return labels.get("__name__", "value")
    if len(named) == 1:
        return next(iter(named.values()))
    return "{" + ", ".join(f'{k}={v}' if k == "p" else f'{k}="{v}"' for k, v in named.items()) + "}"


TEMPO_FIELDS = {"time": "Start time", "traceName": "Trace Name", "spanID": "Span ID", "duration": "Duration"}


def tempo_cell(field, value):
    if field == "Start time":
        return time.strftime("%H:%M", time.localtime(value / 1e9))
    if field == "Duration":
        seconds = value / 1e9
        return f"{seconds:.1f} s" if seconds >= 1 else f"{seconds * 1000:.0f} ms"
    return value


def tempo_rows(panel, expr, start, end):
    body = tempo("/api/search", {"q": expr, "start": start, "end": end, "limit": panel.get("limit", 20), "spss": 1})
    rows = []
    for trace in body.get("traces", []):
        span = trace["spanSets"][0]["spans"][0]
        raw = {"Trace Name": trace.get("rootTraceName", ""), "Span ID": span["spanID"],
               "Start time": int(span["startTimeUnixNano"]), "Duration": int(span.get("durationNanos", 0))}
        for attribute in span.get("attributes", []):
            value = next(iter(attribute["value"].values()), "")
            if value != "nil":
                raw[attribute["key"]] = value
        rows.append(raw)
    if "sort" in panel:
        rows.sort(key=lambda r: r.get(panel["sort"], 0), reverse=True)
    out = []
    for raw in rows:
        labels = {k: tempo_cell(k, v) for k, v in raw.items()}
        for column, (pattern, replacement) in panel.get("rewrite", {}).items():
            if column in labels:
                labels[column] = re.sub(pattern, re.sub(r"\$(\d)", r"\\\1", replacement), str(labels[column]))
        out.append({"q": 0, "name": "", "labels": labels, "value": 0})
    return out


def tempo_series(panel, index, query, start, end, step, ranged):
    if ranged:
        body = tempo("/api/metrics/query_range", {"q": query["expr"], "start": start, "end": end, "step": f"{step}s"})
    else:
        body = tempo("/api/metrics/query", {"q": query["expr"], "start": start, "end": end})
    out = []
    for series in body.get("series", []):
        labels = tempo_labels(series)
        name = renamed(panel, grafana_name(labels))
        if ranged:
            values = [None] * ((end - start) // step + 1)
            for point in series.get("samples", []):
                slot = round((int(point["timestampMs"]) / 1000 - start) / step)
                if 0 <= slot < len(values):
                    values[slot] = point.get("value", 0)
            out.append({"q": index, "name": name, "labels": labels, "v": values})
        else:
            out.append({"q": index, "name": name, "labels": labels, "value": series.get("value", 0)})
    return out


def loki_instant(expr, at):
    params = {"query": expr, "time": f"{at}000000000"}
    url = f"{os.environ['LOKI_URL']}/loki/api/v1/query?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            body = json.load(response)
    except urllib.error.HTTPError as err:
        raise SystemExit(f"loki query failed: {expr}: {err.read().decode(errors='replace')}")
    return body["data"]["result"]

def legend(template, labels):
    if not template:
        return ",".join(f"{k}={v}" for k, v in labels.items() if k != "__name__") or "value"
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: labels.get(m.group(1), ""), template)


def queries(panel):
    if "query" in panel:
        return [{"expr": panel["query"], "legend": panel.get("legend", "")}]
    return panel.get("queries", [])


def platform_versions():
    path = os.path.join(HERE, "..", "..", "..", "kubernetes", "platform", "versions.env")
    pairs = (line.split("=", 1) for line in open(path, encoding="utf-8") if "=" in line and not line.startswith("#"))
    return {k.strip(): v.strip() for k, v in pairs}


def flux_substitute(value, versions):
    def lookup(match):
        if match.group(1) not in versions:
            raise SystemExit(f"constant uses ${{{match.group(1)}}}, which is not in kubernetes/platform/versions.env")
        return versions[match.group(1)]
    return re.sub(r"\$\{(\w+)\}", lookup, value)


def snapshot(spec, now):
    span = int(spec.get("time", "24h")[:-1]) * SECONDS[spec.get("time", "24h")[-1]]
    step = max(60, span // 168)
    versions = platform_versions()
    constants = {k: flux_substitute(str(v["value"]), versions) for k, v in (spec.get("constants") or {}).items()}
    constants.update({k: ".*" for k in spec.get("variables") or {}})
    constants = dict(sorted(constants.items(), key=lambda kv: -len(kv[0])))
    data = []
    for panel in spec["panels"]:
        series = []
        if "row" in panel:
            data.append(series)
            continue
        if panel.get("datasource") == "loki":
            if panel["type"] == "table":
                for index, query in enumerate(queries(panel)):
                    expr = query["expr"].replace("$__range", spec.get("time", "24h"))
                    for name, value in constants.items():
                        expr = expr.replace(f"${name}", value)
                    for r in loki_instant(expr, now):
                        series.append({"q": index, "name": "", "labels": r["metric"], "value": float(r["value"][1])})
                data.append(series)
                continue
            for index, query in enumerate(queries(panel)):
                for labels in loki_lines(query["expr"], now - span, now):
                    series.append({"q": index, "name": "", "labels": labels, "value": 1.0})
            data.append(series)
            continue
        ranged = panel["type"] in RANGED
        if panel.get("datasource") == "tempo":
            window = panel.get("range", spec.get("time", "24h"))
            begin = now - int(window[:-1]) * SECONDS[window[-1]]
            for index, query in enumerate(queries(panel)):
                expr = query["expr"]
                for name, value in constants.items():
                    expr = expr.replace(f"${name}", value)
                query = {**query, "expr": expr}
                if panel["type"] == "table":
                    series += tempo_rows(panel, expr, begin, now)
                else:
                    series += tempo_series(panel, index, query, now - span, now, step, True) if ranged else tempo_series(panel, index, query, begin, now, step, False)
            data.append(series)
            continue
        for index, query in enumerate(queries(panel)):
            expr = query["expr"].replace("$__rate_interval", f"{step}s" if ranged else "5m")
            for name, value in constants.items():
                expr = expr.replace(f"${name}", value)
            if ranged:
                result = prom("query_range", {"query": expr, "start": now - span, "end": now, "step": step})
                for r in result:
                    points = dict((int(t), float(v)) for t, v in r["values"])
                    values = [points.get(now - span + i * step) for i in range(span // step + 1)]
                    series.append({"q": index, "name": legend(query.get("legend"), r["metric"]), "labels": r["metric"], "v": values})
            else:
                for r in prom("query", {"query": expr, "time": now}):
                    series.append({"q": index, "name": legend(query.get("legend"), r["metric"]), "labels": r["metric"], "value": float(r["value"][1])})
        data.append(series)
    return {"start": now - span, "step": step, "panels": data}


def main():
    parser = argparse.ArgumentParser(description="Render dashboard specs as an HTML mock filled with live Prometheus data.")
    parser.add_argument("out")
    parser.add_argument("specs", nargs="+")
    args = parser.parse_args()
    now = int(time.time()) // 60 * 60
    mocks = []
    for path in args.specs:
        with open(path, encoding="utf-8") as handle:
            spec = yaml.safe_load(handle)
        mocks.append({"spec": spec, "data": snapshot(spec, now)})
    with open(os.path.join(HERE, "kit.html"), encoding="utf-8") as handle:
        kit = handle.read()
    payload = json.dumps(mocks, separators=(",", ":")).replace("</", "<\\/")
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.write(kit.replace("/*MOCKS*/[]", payload))
    print(args.out)


if __name__ == "__main__":
    sys.exit(main())
