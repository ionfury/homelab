import http.server
import json
import logging
import os
import re
import threading
import time
import urllib.request

import agent
import discord
import mcp
import store
import tools

POLL_SECONDS = 30
FEEDBACK_SECONDS = 300
FEEDBACK_DAYS = 7
SETTLE_SECONDS = 90
CLOSE_SECONDS = 600
REOPEN_SECONDS = 86400
POST_AGE_SECONDS = 13 * 3600
MAX_ATTEMPTS = 2
VOLATILE = {"uid", "instance", "container_id", "id", "image_id", "key", "endpoint", "job", "service", "metrics_path", "prometheus", "severity"}
RESOLUTIONS = {"fix_cause": "Fix the cause", "fix_alert": "Correct the alert rule", "silence": "Silence, because the fix is blocked"}
QUOTES = {"exact": "✅", "reworded": "✏️ reworded:", "unknown": "❓ has numbers I never read:"}
STATUS = {"confirmed": "confirmed by the model", "likely": "likely", "unknown": "not found"}
log = logging.getLogger("triage")


def firing(url):
    query = "/api/v2/alerts?active=true&silenced=false&inhibited=false"
    with urllib.request.urlopen(url + query, timeout=20) as r:
        alerts = json.load(r)
    return [a for a in alerts if any(x["name"].endswith("discord") for x in a["receivers"])]


def subject(labels):
    kept = {k: tools.workload(v) if k == "pod" else v for k, v in labels.items() if k not in VOLATILE}
    return json.dumps(kept, sort_keys=True)


def scope(alerts):
    names = []
    for a in alerts:
        l = a["labels"]
        name = next((l[k] for k in ("canary_name", "persistentvolumeclaim", "deployment", "statefulset", "daemonset", "job_name", "pod", "container", "name", "disk", "node")
                     if l.get(k)), l.get("namespace", ""))
        if name and name not in names:
            names.append(name)
    return ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")


class Service:
    def __init__(self):
        env = os.environ
        self.alertmanager = env["ALERTMANAGER_URL"]
        self.model = (env["MODEL_URL"], env["MODEL_KEY"])
        self.gateway = mcp.from_env()
        self.repo = tools.Repo(env["DATA_DIR"] + "/repo", env["REPO_URL"])
        self.store = store.Store(env["DATA_DIR"] + "/triage.db")
        self.discord = discord.Discord(env["DISCORD_TOKEN"], env["DISCORD_CHANNEL"])
        self.last_poll = time.time()
        self.last_seconds = 0
        self.outcomes = {"answered": 0, "failed": 0, "skipped": 0}
        self.store.run("update incidents set state = 'queued' where state = 'running'")

    def poll(self):
        now = time.time()
        alerts = firing(self.alertmanager)
        current = {}
        for a in alerts:
            current.setdefault(subject(a["labels"]), []).append(a)
        known = self.store.known(now - REOPEN_SECONDS)
        groups = {}
        for s, found in current.items():
            if s in known:
                continue
            l = found[0]["labels"]
            groups.setdefault((l["alertname"], l.get("namespace", "")), {})[s] = found
        for (name, _), subjects in groups.items():
            members = [a for found in subjects.values() for a in found]
            if now - min(tools.parse_time(a["startsAt"]) for a in members) < SETTLE_SECONDS:
                continue
            severity = "critical" if any(a["labels"].get("severity") == "critical" for a in members) else "warning"
            compact = [{"labels": a["labels"], "description": a["annotations"].get("description") or a["annotations"].get("summary", ""),
                        "summary": a["annotations"].get("summary", ""), "dashboard": a["annotations"].get("dashboard_url", "")} for a in members[:20]]
            incident = self.store.add(name, scope(members), severity, compact, list(subjects), now)
            log.info("queued %s %s", incident, name)
        self.track({known[s] for s in current if s in known}, now)
        self.find_posts(now)
        self.last_poll = time.time()

    def track(self, active, now):
        for i in self.store.rows("select * from incidents where closed is null or closed > ?", now - REOPEN_SECONDS):
            if i["id"] in active:
                if i["closed"]:
                    self.store.update(i["id"], closed=None, missing_since=None)
                    if i["thread"]:
                        self.discord.post("This alert is firing again. I won't investigate it a second time within a day; the note above still stands.", i["thread"])
                elif i["missing_since"]:
                    self.store.update(i["id"], missing_since=None)
            elif i["closed"] is None and now - i["created"] > POLL_SECONDS:
                if not i["missing_since"]:
                    self.store.update(i["id"], missing_since=now)
                elif now - i["missing_since"] > CLOSE_SECONDS:
                    self.store.update(i["id"], closed=now)

    def find_posts(self, now):
        waiting = self.store.rows("select * from incidents where host is null and thread is null and state in ('queued', 'running') order by id")
        taken = {r["host"] for r in self.store.rows("select host from incidents where host is not null")} if waiting else set()
        for i in waiting:
            alerts = json.loads(i["alerts"])
            texts = [a["summary"] for a in alerts] + i["scope"].split(", ")
            host = self.discord.alert_post(i["name"], texts, i["created"] - POST_AGE_SECONDS, taken)
            if host:
                self.store.update(i["id"], host=host)
                taken.add(host)
                self.discord.react(host, "👀")

    def publish(self):
        self.store.run("update incidents set announced = 1 where state = 'skipped'")
        for i in self.store.rows("select * from incidents where announced = 0 and state in ('answered', 'failed') order by id"):
            if not i["thread"]:
                if not i["host"]:
                    i["host"] = self.discord.post(f"🔎 **{i['name']}** {i['scope']}")
                    self.store.update(i["id"], host=i["host"])
                i["thread"] = self.discord.thread(i["host"], thread_name(i))
                self.store.update(i["id"], thread=i["thread"])
            if not i["message"]:
                i["message"] = self.discord.post(headline(i), i["thread"])
                self.store.update(i["id"], message=i["message"])
            if i["state"] == "answered":
                for emoji in ("👍", "👎"):
                    self.discord.react(i["message"], emoji, i["thread"])
                self.discord.post_long(details(i), i["thread"])
            self.store.update(i["id"], announced=1)

    def work_once(self):
        found = self.store.rows("select * from incidents where state = 'queued' order by severity = 'critical' desc, id limit 1")
        if not found:
            return False
        i = found[0]
        if i["missing_since"] or i["closed"]:
            self.finish(i, "skipped", None)
            return True
        self.store.update(i["id"], state="running", attempts=i["attempts"] + 1)
        try:
            self.repo.refresh()
            result = agent.investigate(json.loads(i["alerts"]), self.gateway, self.repo, *self.model)
        except Exception as e:
            log.exception("incident %s failed", i["id"])
            result = {"note": None, "error": f"{type(e).__name__}: {str(e)[:300]}", "seconds": 0}
        if result["note"]:
            self.finish(i, "answered", result)
        elif i["attempts"] + 1 < MAX_ATTEMPTS:
            self.store.update(i["id"], state="queued", result=json.dumps(result))
            time.sleep(60)
        else:
            self.finish(i, "failed", result)
        return True

    def finish(self, incident, state, result):
        self.store.update(incident["id"], state=state, finished=time.time(), result=json.dumps(result) if result else None)
        self.outcomes[state] += 1
        if result:
            self.last_seconds = result["seconds"]
        log.info("incident %s %s after %s s", incident["id"], state, result["seconds"] if result else 0)

    def feedback(self):
        since = time.time() - FEEDBACK_DAYS * 86400
        for i in self.store.rows("select * from incidents where state = 'answered' and announced = 1 and finished > ?", since):
            for m in self.discord.messages(i["thread"]):
                if m["id"] == i["message"]:
                    votes = {r["emoji"]["name"]: r["count"] - bool(r.get("me")) for r in m.get("reactions") or []}
                    self.store.update(i["id"], up=votes.get("👍", 0), down=votes.get("👎", 0))
                elif not m["author"].get("bot") and m.get("content"):
                    self.store.run("insert or replace into replies values (?, ?, ?, ?)", m["id"], i["id"], m["content"], m["timestamp"])

    def metrics(self):
        queued = self.store.rows("select count(*) n from incidents where state in ('queued', 'running')")[0]["n"]
        votes = self.store.rows("select coalesce(sum(up), 0) up, coalesce(sum(down), 0) down from incidents")[0]
        lines = ["# TYPE alert_triage_incidents_total counter"]
        lines += [f'alert_triage_incidents_total{{outcome="{k}"}} {v}' for k, v in self.outcomes.items()]
        lines += ["# TYPE alert_triage_queue gauge", f"alert_triage_queue {queued}",
                  "# TYPE alert_triage_last_poll_timestamp_seconds gauge", f"alert_triage_last_poll_timestamp_seconds {self.last_poll:.0f}",
                  "# TYPE alert_triage_last_duration_seconds gauge", f"alert_triage_last_duration_seconds {self.last_seconds}",
                  "# TYPE alert_triage_votes gauge", f'alert_triage_votes{{vote="up"}} {votes["up"]}', f'alert_triage_votes{{vote="down"}} {votes["down"]}']
        return "\n".join(lines) + "\n"


def thread_name(incident):
    note = json.loads(incident["result"])["note"]
    if not note:
        return f"⚠️ No triage: {incident['name']}"
    unsure = " (unsure)" if doubtful(note) else ""
    return f"{'🔴 Act now' if note['urgency'] == 'act_now' else '🟡 Can wait'}{unsure}: {note['summary']}"


def unknown_quotes(note):
    return sum(e.get("match") == "unknown" for e in note["evidence"])


def doubtful(note):
    return not note["evidence"] or unknown_quotes(note) or note["escalate"] or note["cause_status"] == "unknown" or note["confidence"] == "low"


def headline(incident):
    title = f"**{incident['name']}** {incident['scope']}"
    result = json.loads(incident["result"])
    if incident["state"] == "failed":
        return f"⚠️ {title}\n**No triage.** {result['error'][:600]}\nPlease look at this one yourself."
    note = result["note"]
    urgency = "🔴 **Act now**" if note["urgency"] == "act_now" else "🟡 **Can wait**"
    lines = [f"{urgency} · {title}", f"**Cause ({STATUS[note['cause_status']]}):** {note['cause'][:700]}", f"**Next step:** {note['next_step'][:600]}"]
    if doubtful(note):
        lines.append("⚠️ I'm not sure about this one. Check the evidence below first.")
    if not note["evidence"]:
        lines.append("⚠️ No evidence quoted.")
    elif unknown_quotes(note):
        lines.append(f"⚠️ {unknown_quotes(note)} of {len(note['evidence'])} quotes contain numbers I never read.")
    lines.append(f"-# Unproven test model, {result['seconds'] / 60:.1f} min. React 👍 or 👎, and reply here if it's wrong.")
    return "\n".join(lines)


def details(incident):
    result = json.loads(incident["result"])
    note = result["note"]
    lines = [note["summary"], "", "**Evidence**"]
    for e in note["evidence"]:
        mark = QUOTES.get(e.get("match"), "•")
        quote = e["quote"].replace("`", "'").replace("\n", " ")[:500]
        lines += [f"{mark} `{quote}`", f"-# {e['shows'][:400]}"]
    lines += ["", f"**Why this urgency:** {note['urgency_reason']}", f"**How to close it:** {RESOLUTIONS[note['resolution']]}. {note['resolution_reason']}",
              f"**Still unknown:** {note['unknowns'] or 'nothing listed'}"]
    links = sorted({a["dashboard"] for a in json.loads(incident["alerts"]) if a.get("dashboard")})
    lines += [f"**Dashboard:** {link}" for link in links[:2]]
    lines.append(f"-# Incident {incident['id']}, {result['calls']} checks, confidence {note['confidence']}")
    return "\n".join(lines)


def loop(name, seconds, step):
    while True:
        try:
            step()
        except Exception:
            log.exception("%s failed", name)
        time.sleep(seconds)


def work_loop(service):
    while True:
        try:
            if service.work_once():
                continue
        except Exception:
            log.exception("worker failed")
        time.sleep(5)


def handler(service):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/healthz":
                healthy = time.time() - service.last_poll < 600
                return self.reply(200 if healthy else 503, "text/plain", "ok\n" if healthy else "no successful poll for 10 minutes\n")
            if self.path == "/metrics":
                return self.reply(200, "text/plain; version=0.0.4", service.metrics())
            if self.path == "/incidents":
                rows = service.store.rows("select id, name, scope, state, created, finished, closed, up, down from incidents order by id")
                return self.reply(200, "application/json", json.dumps(rows))
            wanted = re.fullmatch(r"/incidents/(\d+)", self.path)
            found = service.store.rows("select * from incidents where id = ?", int(wanted[1])) if wanted else []
            if found:
                replies = service.store.rows("select content, created from replies where incident = ?", found[0]["id"])
                return self.reply(200, "application/json", json.dumps({**found[0], "replies": replies}))
            return self.reply(404, "text/plain", "not found\n")

        def reply(self, code, kind, text):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    service = Service()
    jobs = [("poll", POLL_SECONDS, service.poll), ("publish", 10, service.publish), ("feedback", FEEDBACK_SECONDS, service.feedback)]
    for name, seconds, step in jobs:
        threading.Thread(target=loop, args=(name, seconds, step), daemon=True).start()
    threading.Thread(target=work_loop, args=(service,), daemon=True).start()
    http.server.ThreadingHTTPServer(("", 8080), handler(service)).serve_forever()


if __name__ == "__main__":
    main()
