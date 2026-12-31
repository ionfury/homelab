import collections
import datetime
import json
import os
import re
import subprocess
import time

import mcp

NOISE_LABELS = {"endpoint", "service", "prometheus", "instance", "uid", "container_id", "id", "image_id", "metrics_path", "job"}
COMMON_WORDS = re.compile(
    r"\d{3}|^(system|check|http|monitoring|media|data|platform|config|canary|controller|manager|server|exporter|certificate"
    r"|kube|metrics|state|health|checker|operator|flux|gateway|default|main|internal|external|service)$"
)
NAME_LABELS = ("namespace", "exported_namespace", "name", "pod", "deployment", "job_name", "job", "persistentvolumeclaim",
               "canary_name", "container", "destination_service_name", "service_name")
HIDDEN_PATHS = {".git", ".claude", "CLAUDE.md"}
DAY = 86400


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def short(t):
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%m-%d %H:%M")


def parse_time(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def number(v):
    f = float(v)
    return f"{f:.4g}" if abs(f) < 1e6 else f"{f:.3e} ({f / 1e9:.2f}G)"


class Repo:
    def __init__(self, path, url):
        self.path = path
        self.url = url

    def git(self, *args):
        return subprocess.run(["git", *args], capture_output=True, text=True, check=True, timeout=300).stdout

    def refresh(self):
        since = "--shallow-since=" + iso(time.time() - 15 * DAY)
        if not os.path.isdir(self.path + "/.git"):
            self.git("clone", "--quiet", "--single-branch", "--branch", "main", since, self.url, self.path)
            return
        self.git("-C", self.path, "fetch", "--quiet", since, "origin", "main")
        self.git("-C", self.path, "reset", "--quiet", "--hard", "FETCH_HEAD")

    def recent_changes(self, now):
        return self.git("-C", self.path, "log", "--first-parent", "--since=" + iso(now - 14 * DAY), "--format=%n%h %cI %s", "--name-only")


class Toolbox:
    def __init__(self, alerts, now, gateway, repo):
        self.alerts = alerts
        self.now = now
        self.gateway = gateway
        self.repo = repo
        self.root = os.path.realpath(repo.path)
        self.log = []

    def prom(self, expr, back=0, step=None):
        if back:
            result = self.gateway.call("grafana_query_prometheus", expr=expr, queryType="range", startTime=iso(self.now - back * 60),
                                       endTime=iso(self.now), stepSeconds=step or max(60, back))
        else:
            result = self.gateway.call("grafana_query_prometheus", expr=expr, queryType="instant", endTime=iso(self.now))
        return result.get("data") or []

    def loki(self, query, back, limit):
        result = self.gateway.call("grafana_query_loki_logs", logql=query, format="loki", limit=limit, direction="backward",
                                   startRfc3339=iso(self.now - back * 60), endRfc3339=iso(self.now))
        return (result.get("data") or {}).get("result") or []

    def similar_metrics(self, words):
        found = self.gateway.call("grafana_list_prometheus_metric_names", regex=".*(" + "|".join(words) + ").*", limit=1000,
                                  startRfc3339=iso(self.now - 3600), endRfc3339=iso(self.now))
        names = found if isinstance(found, list) else next((v for v in found.values() if isinstance(v, list)), [])
        return sorted(names, key=lambda n: -sum(w in n for w in words))[:15]

    def query_metrics(self, promql, minutes_back=0):
        try:
            series = self.prom(promql, int(minutes_back or 0))
        except mcp.ToolError as e:
            return f"QUERY ERROR: {e}\nExample of a valid query: kubelet_volume_stats_available_bytes{{namespace=\"media\"}}"
        if not series:
            words = re.findall(r"[a-z]{4,}", promql.lower())[:3]
            near = self.similar_metrics(words) if words else []
            return "NO DATA. The metric name or a label may be wrong." + (" Metric names that look similar: " + ", ".join(near) if near else "")
        common = set.intersection(*[set(s["metric"].items()) for s in series]) if len(series) > 1 else set()
        shared = {k: v for k, v in common if k not in NOISE_LABELS}
        out = [f"{len(series)} series" + (f", all with {shared}" if common else "")]
        for s in series[:20]:
            label = ",".join(f"{k}={v}" for k, v in s["metric"].items() if (k, v) not in common and k not in NOISE_LABELS) or "value"
            if "value" in s:
                out.append(f"{label}: {number(s['value'][1])}")
                continue
            points = [(t, float(v)) for t, v in s["values"]]
            values = [v for _, v in points]
            line = (f"{label}: first {number(values[0])} at {short(points[0][0])}, last {number(values[-1])} at {short(points[-1][0])}, "
                    f"min {number(min(values))}, max {number(max(values))}")
            changes = [(t, a, b) for (_, a), (t, b) in zip(points, points[1:]) if a != b]
            if 0 < len(changes) <= 3:
                line += "; changed " + ", ".join(f"{number(a)}->{number(b)} at {short(t)}" for t, a, b in changes)
            out.append(line)
        if len(series) > 20:
            out.append(f"... {len(series) - 20} more series not shown; narrow the query or use topk")
        return "\n".join(out)

    def search_logs(self, namespace, pod="", contains="", minutes_back=60):
        pod_text = re.sub(r'\\|"', "", pod or "")
        extra = f', pod=~".*{pod_text}.*"' if pod_text else ', job!="loki.source.kubernetes_events"'
        query = f'{{namespace="{namespace}"{extra}}}' + (f' |~ {json.dumps("(?i)" + contains)}' if contains else "")
        try:
            streams = self.loki(query, int(minutes_back or 60), 200)
        except mcp.ToolError as e:
            return f"QUERY ERROR: {e}"
        return fold(streams) or (f"NO LOG LINES in {namespace} matching pod={pod or 'any'} text={contains or 'any'} in the last "
                                 f"{minutes_back} minutes. Try a wider time, fewer filters, or get_events.")

    def get_events(self, namespace, object="", minutes_back=120):
        query = f'{{job="loki.source.kubernetes_events", namespace="{namespace}"}}' + (f" |= {json.dumps(object)}" if object else "")
        groups = collections.OrderedDict()
        for stream in self.loki(query, int(minutes_back or 120), 500):
            for t, line in entries(stream):
                f = dict(re.findall(r'(\w+)=("(?:[^"\\]|\\.)*"|\S+)', line))
                key = (f.get("type"), f.get("reason"), f.get("kind"), workload(f.get("name", "")))
                add(groups, key, t, f.get("msg", "")[:350])
        ordered = sorted(groups.items(), key=lambda i: (i[0][0] != "Warning", -i[1][2]))[:14]
        lines = [f"{k[0]} {k[1]} {k[2]}/{k[3]} x{n} {short(a / 1e9)}..{short(b / 1e9)}: {m}" for k, (n, a, b, m) in ordered]
        return "\n".join(lines) or f"NO EVENTS in {namespace} for {object or 'any object'} in the last {minutes_back} minutes."

    def resolve(self, path):
        full = os.path.realpath(os.path.join(self.root, path or "."))
        inside = full == self.root or full.startswith(self.root + os.sep)
        hidden = inside and os.path.relpath(full, self.root).split(os.sep)[0] in HIDDEN_PATHS
        return full if inside and not hidden and os.path.exists(full) else None

    def search_repo(self, pattern, path=""):
        base = self.resolve(path)
        if not base:
            return f"NO SUCH PATH: {path}. Top level: {', '.join(sorted(set(os.listdir(self.root)) - HIDDEN_PATHS))}"
        prefix = self.root + "/"
        found = subprocess.run(["grep", "-rniE", "--exclude-dir=.git", "--exclude-dir=.claude", "--exclude-dir=dashboards", "--exclude=CLAUDE.md",
                                "-e", pattern, base], capture_output=True, text=True, errors="replace", timeout=60)
        lines = [line.replace(prefix, "")[:220] for line in found.stdout.splitlines()]
        files = []
        if re.fullmatch(r"[\w.-]+", pattern):
            listed = subprocess.run(["find", base, "-not", "-path", "*/.git/*", "-not", "-path", "*/.claude/*", "-iname", f"*{pattern}*"],
                                    capture_output=True, text=True, timeout=60)
            files = [f"file: {f.replace(prefix, '')}" for f in listed.stdout.splitlines()[:8]]
        more = f"\n... {len(lines) - 25} more matches; narrow with path" if len(lines) > 25 else ""
        return "\n".join(files + lines[:25]) + more or "NO MATCHES"

    def read_file(self, path, start_line=1):
        full = self.resolve(path)
        if not full or not os.path.isfile(full):
            return f"NO SUCH FILE: {path}. Use search_repo to find it."
        with open(full, errors="replace") as f:
            lines = f.read().splitlines()
        first = max(1, int(start_line or 1))
        shown = "\n".join(f"{i} {line[:220]}" for i, line in enumerate(lines[first - 1:first + 119], first))
        more = f"\n... file has {len(lines)} lines; continue with start_line={first + 120}" if len(lines) > first + 119 else ""
        return shown + more

    def call(self, name, args):
        if name not in NAMES:
            result = f"NO SUCH TOOL: {name}. Tools: {', '.join(NAMES)}"
        else:
            try:
                result = getattr(self, name)(**args)
            except TypeError as e:
                result = f"BAD ARGUMENTS: {e}"
            except Exception as e:
                result = f"ERROR: {type(e).__name__}: {str(e)[:300]}"
        self.log.append(result)
        return result[:6000] + ("\n... cut" if len(result) > 6000 else "")

    def rule(self, name):
        for source in ("prometheus", "loki"):
            found = self.gateway.call("grafana_alerting_rules_read", operation="list", datasource_uid=source, search_rule_name=name, limit_alerts=0)
            matches = [r for r in found.get("rules") or [] if r["title"] == name]
            if matches:
                return matches[:2]
        return []

    def rule_facts(self):
        out, seen, began = [], set(), self.now
        for alert in self.alerts:
            name = alert["labels"]["alertname"]
            if name in seen:
                continue
            seen.add(name)
            for r in self.rule(name):
                expr = re.sub(r"\n *", " ", r["query"])[:500]
                out.append(f"RULE {name}: {expr} (for {duration_minutes(r.get('for', ''))} min)")
            history = self.prom(f'ALERTS{{alertname="{name}",alertstate="firing"}}', 7 * 1440, 1800)
            starts = [float(s["values"][0][0]) for s in history if s["values"][-1][0] >= self.now - 3600]
            if starts:
                began = min(began, min(starts))
                earlier = " or earlier" if min(starts) <= self.now - 7 * DAY + 1800 else ""
                out.append(f"  started firing about {short(min(starts))}{earlier}")
        others = collections.Counter(
            (s["metric"]["alertname"], s["metric"].get("namespace", ""))
            for s in self.prom('ALERTS{alertstate="firing",alertname!~"Watchdog|InfoInhibitor"}') if s["metric"]["alertname"] not in seen)
        out.append("OTHER ALERTS FIRING NOW: " + (", ".join(f"{a} {n} x{c}" for (a, n), c in others.items()) or "none"))
        return out, began

    def change_facts(self, began):
        words = search_words(self.alerts)
        near, rest = [], []
        head = files = ""
        for block in self.repo.recent_changes(self.now).split("\n\n"):
            first = block.strip().split("\n")[0]
            if re.match(r"^[0-9a-f]{7,} \d{4}-", first):
                head, files = first, ""
            else:
                files = block
            if not head:
                continue
            when = parse_time(head.split()[1])
            line = f"{short(when)} {' '.join(head.split()[2:])[:120]}"
            hit = any(re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", (head + files).lower()) for w in words)
            if hit and line not in near:
                near.append(line)
                rest = [r for r in rest if r != line]
            elif began - DAY < when and line not in near and line not in rest:
                rest.append(line)
        before = [r for r in rest if r[:11] <= short(began)][:12]
        after = [r for r in rest if r[:11] > short(began)]
        return [f"MERGES IN 14 DAYS THAT MENTION {', '.join(sorted(words)) or 'the alert'}:\n" + ("\n".join(near[:14]) or "none"),
                "OTHER MERGES IN THE 24 H BEFORE THE START:\n" + ("\n".join(before) or "none")
                + (f"\n({len(after)} more merged since)" if after else "")]

    def briefing(self):
        namespaces = []
        for alert in self.alerts:
            for k in ("exported_namespace", "namespace"):
                ns = alert["labels"].get(k)
                if ns and ns not in namespaces:
                    namespaces.append(ns)
        out, began = self.rule_facts()
        for ns in namespaces[:3]:
            out.append(f"RECENT EVENTS in {ns} (2 h):\n" + "\n".join(self.get_events(ns).splitlines()[:6]))
        for ns in namespaces[:2]:
            errors = self.search_logs(ns, "", "error|fail|fatal|denied|refused|timeout|no space", 60)
            out.append(f"ERROR LINES in {ns} pod logs (1 h):\n" + "\n".join(x for x in errors.splitlines()[1:] if x.strip())[:2200])
        out += self.change_facts(began)
        self.log.append("\n".join(out))
        return self.log[-1]


def entries(stream):
    return ((int(v[0]), v[1]) for v in stream["values"])


def add(groups, key, t, text):
    e = groups.setdefault(key, [0, t, t, text])
    e[0] += 1
    e[1] = min(e[1], t)
    e[2] = max(e[2], t)


def fold(streams):
    groups, total = {}, 0
    for stream in streams:
        source = stream["stream"].get("pod") or stream["stream"].get("app") or ""
        for t, line in entries(stream):
            total += 1
            add(groups, (source, re.sub(r"0x[0-9a-f]+|[0-9a-f]{8,}|\d+", "#", line)[:160]), t, line[:320])
    if not groups:
        return ""
    ordered = sorted(groups.items(), key=lambda i: -i[1][2])[:18]
    return f"{total} lines, {len(groups)} distinct; newest first\n" + "\n".join(
        f"[{k[0]}] x{n} {short(a / 1e9)}..{short(b / 1e9)}: {line}" for k, (n, a, b, line) in ordered)


def workload(name):
    return re.sub(r"-[0-9a-z]{5,10}(-[0-9a-z]{5})?$", "", name)


def duration_minutes(text):
    units = {"h": 60, "m": 1, "s": 1 / 60}
    return int(sum(float(n) * units[u] for n, u in re.findall(r"([\d.]+)([hms])(?!s)", text)))


def search_words(alerts):
    words = set()
    for alert in alerts:
        labels = alert["labels"]
        for k in NAME_LABELS:
            for w in re.split(r"[^a-z0-9]+", labels.get(k, "").lower()):
                if len(w) > 3 and not re.fullmatch(r"(?=.*\d)[a-z0-9]{5,10}", w) and not COMMON_WORDS.search(w):
                    words.add(w)
        for k in ("name", "canary_name", "persistentvolumeclaim", "container"):
            if len(labels.get(k, "")) > 6:
                words.add(labels[k].lower())
    return words


def spec(name, description, required, **properties):
    return {"type": "function", "function": {"name": name, "description": description, "parameters": {
        "type": "object", "required": required, "properties": {k: {"type": t, "description": d} for k, (t, d) in properties.items()}}}}


SPEC = [
    spec("query_metrics", "Run a PromQL query. With minutes_back it shows how the value changed over that time.", ["promql"],
         promql=("string", "PromQL expression"), minutes_back=("integer", "0 for the value now, or how far back to look, up to 20160")),
    spec("search_logs", "Search pod logs. Returns distinct lines with counts.", ["namespace"], namespace=("string", "Kubernetes namespace"),
         pod=("string", "part of the pod name, optional"), contains=("string", "text or regex to look for, optional"),
         minutes_back=("integer", "how far back, default 60")),
    spec("get_events", "Kubernetes events: failed mounts, pulls, probes, restarts, reconcile errors.", ["namespace"],
         namespace=("string", "Kubernetes namespace"), object=("string", "part of the object name, optional"),
         minutes_back=("integer", "how far back, default 120")),
    spec("search_repo", "Search the git repository of cluster configuration, runbooks and decisions. Matches file names and contents.", ["pattern"],
         pattern=("string", "text or regex"), path=("string", "folder to search, for example kubernetes/clusters/live or docs, optional")),
    spec("read_file", "Read 120 lines of a repository file.", ["path"], path=("string", "file path from search_repo"),
         start_line=("integer", "first line, default 1")),
]
NAMES = [t["function"]["name"] for t in SPEC]
