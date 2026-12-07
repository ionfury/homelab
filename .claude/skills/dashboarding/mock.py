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
            for index, query in enumerate(queries(panel)):
                for labels in loki_lines(query["expr"], now - span, now):
                    series.append({"q": index, "name": "", "labels": labels, "value": 1.0})
            data.append(series)
            continue
        ranged = panel["type"] in RANGED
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
