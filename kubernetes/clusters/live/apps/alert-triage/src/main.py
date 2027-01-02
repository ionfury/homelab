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
import related
import store
import tools

POLL_SECONDS = 30
FEEDBACK_SECONDS = 300
FEEDBACK_DAYS = 7
SETTLE_SECONDS = 90
CLOSE_SECONDS = 600
REOPEN_SECONDS = 86400
POST_AGE_SECONDS = 13 * 3600
ORPHAN_SECONDS = 600
STALE_SECONDS = 120
REFIRE_SECONDS = 120
RELATED_SECONDS = 3600
MAX_ATTEMPTS = 2
VOLATILE = {"uid", "instance", "container_id", "id", "image_id", "key", "endpoint", "job", "service", "metrics_path", "prometheus", "severity"}
SAME = "🔁 Already analysed"
RELATED = "🔗 Probably the same cause"
NOT_ANALYSED = "⚪ **This alert stopped before it could be analysed.**\nIt cleared or was silenced first. If it fires again, it gets an analysis."
log = logging.getLogger("triage")


def firing(url):
    query = "/api/v2/alerts?active=true&silenced=false&inhibited=false"
    with urllib.request.urlopen(url + query, timeout=20) as r:
        alerts = json.load(r)
    return [a for a in alerts if any(x["name"].endswith("discord") for x in a["receivers"])]


def compact(alerts):
    return [{"labels": a["labels"], "description": a["annotations"].get("description") or a["annotations"].get("summary", ""),
             "summary": a["annotations"].get("summary", ""), "dashboard": a["annotations"].get("dashboard_url", "")} for a in alerts[:20]]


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


def post_texts(alerts):
    return [a["summary"] for a in alerts] + scope(alerts).split(", ")


def group(incident):
    return incident["name"], json.loads(incident["alerts"])[0]["labels"].get("namespace") or None


def note_of(incident):
    return (json.loads(incident["result"]) if incident["result"] else {}).get("note")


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
        self.polled = False
        self.last_seconds = 0
        self.outcomes = {"answered": 0, "failed": 0, "skipped": 0, "linked": 0}
        self.active = {}
        self.store.run("update incidents set state = 'queued' where state = 'running'")

    def poll(self):
        now = time.time()
        alerts = firing(self.alertmanager)
        current = {}
        for a in alerts:
            current.setdefault(subject(a["labels"]), []).append(a)
        known = self.store.known(now - REOPEN_SECONDS)
        known = {s: i for s, i in known.items() if s not in current or not self.escalated(i, current[s])}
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
            incident = self.store.add(name, scope(members), severity, compact(members), list(subjects), now)
            log.info("queued %s %s", incident, name)
        active = {}
        for s, found in current.items():
            if s in known:
                active.setdefault(known[s], []).extend(found)
        self.track(active, now)
        self.active = {i: compact(found) for i, found in active.items()
                       if (found[0]["labels"]["alertname"], found[0]["labels"].get("namespace", "")) not in groups}
        self.find_posts(now)
        self.last_poll = time.time()
        self.polled = True

    def escalated(self, incident, alerts):
        i = self.store.rows("select * from incidents where id = ?", incident)[0]
        if i["severity"] == "critical" or i["state"] in ("queued", "running") or not any(a["labels"].get("severity") == "critical" for a in alerts):
            return False
        note = note_of(self.root(i))
        return not note or note["urgency"] != "act_now"

    def root(self, incident):
        if incident["state"] != "linked":
            return incident
        return self.store.rows("select * from incidents where id = ?", incident["parent"])[0]

    def track(self, active, now):
        for i in self.store.rows("select * from incidents where closed is null or closed > ?", now - REOPEN_SECONDS):
            if i["id"] in active:
                if i["missing_since"]:
                    again = now - i["missing_since"] >= REFIRE_SECONDS
                    self.store.update(i["id"], closed=None, missing_since=None, fires=i["fires"] + again, last_fired=now if again else i["last_fired"])
                if i["state"] == "linked" and now - i["created"] > RELATED_SECONDS:
                    parent = self.root(i)
                    if parent["closed"] and now - parent["closed"] > RELATED_SECONDS:
                        self.store.update(i["id"], state="queued", solo=1, parent=None, announced=0)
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
            host = self.discord.alert_post(i["name"], post_texts(alerts), alerts[0]["labels"].get("namespace"), i["created"] - POST_AGE_SECONDS, taken)
            if host:
                self.store.update(i["id"], host=host)
                taken.add(host)
                self.discord.react(host, "👀")

    def publish(self):
        self.store.run("update incidents set announced = 1 where state = 'skipped'")
        for i in self.store.rows("select * from incidents where announced = 0 and state in ('answered', 'failed') order by id"):
            try:
                self.announce(i)
            except (RuntimeError, OSError) as e:
                log.warning("incident %s not published: %s", i["id"], e)
                if "10008" in str(e) and not i["thread"]:
                    self.store.update(i["id"], host=None)

    def announce(self, i):
        if not i["thread"]:
            if not i["host"]:
                i["host"] = self.discord.post(f"🔎 **{i['name']}** {i['scope']}")
                self.store.update(i["id"], host=i["host"])
            i["thread"] = self.discord.thread(i["host"], thread_name(i))
            self.store.update(i["id"], thread=i["thread"])
        if not i["message"]:
            i["message"] = self.discord.post(answer(i, self.earlier(i)), i["thread"])
            self.store.update(i["id"], message=i["message"])
        if i["state"] == "answered":
            for emoji in ("👍", "👎"):
                self.discord.react(i["message"], emoji, i["thread"])
        self.store.update(i["id"], announced=1)

    def earlier(self, incident):
        lines = []
        for column, text in (("previous", "🔁 Seen before"), ("parent", RELATED)):
            found = self.store.rows("select * from incidents where id = ?", incident[column])
            target = self.root(found[0]) if found else None
            if target and target["thread"] and note_of(target):
                lines.append(f"{text}: {mention(target)}")
        return lines

    def connect(self):
        now = time.time()
        if self.polled and now - self.last_poll < STALE_SECONDS:
            self.link_posts(self.active, now)
        self.tallies()

    def link_posts(self, active, now):
        incidents = self.store.rows("select * from incidents order by id desc")
        done = {r["id"] for r in self.store.rows("select id from posts")}
        done |= {i["host"] for i in incidents if i["host"] and i["state"] not in ("linked", "skipped")}
        busy = {i["name"] for i in incidents if i["state"] in ("queued", "running") or (i["state"] in ("answered", "failed") and not i["announced"])}
        finished = [(i, self.root(i)) for i in incidents if i["state"] in ("answered", "failed", "linked")]
        finished = [(i, root) for i, root in finished if root["thread"] and root["announced"]]
        for m in self.discord.recent(now - POST_AGE_SECONDS):
            alert = discord.alert_of(m)
            age = now - discord.sent_at(m["id"])
            if not alert or m.get("thread") or m["id"] in done or alert[0] in busy:
                continue
            found = [(i, root) for i, root in finished if m["id"] == i["host"] or i["id"] in active
                     and discord.matches(m, i["name"], post_texts(active[i["id"]]), active[i["id"]][0]["labels"].get("namespace"))]
            if not found:
                firing_now = [(i, root) for i, root in finished if i["id"] in active and group(i) == alert]
                found = firing_now if len(firing_now) == 1 else []
            if not found and age < ORPHAN_SECONDS:
                continue
            found = found or self.latest(finished, alert, now)
            try:
                if found:
                    same = any(i["state"] != "linked" for i, _ in found)
                    threads = list(dict.fromkeys(mention(root) for _, root in found))[:3]
                    self.discord.reply(m["id"], f"{SAME if same else RELATED}: {' '.join(threads)}")
                else:
                    thread = self.discord.thread(m["id"], f"⚪ Not analysed: {alert[0]}")
                    self.discord.post(NOT_ANALYSED, thread)
                self.store.run("insert or replace into posts values (?, ?)", m["id"], now)
            except (RuntimeError, OSError) as e:
                log.warning("post %s not linked: %s", m["id"], e)

    def latest(self, finished, alert, now):
        for i, root in finished:
            if group(i) == alert and (not i["closed"] or i["closed"] > now - REOPEN_SECONDS):
                return [(i, root)]
        return []

    def tallies(self):
        recent = time.time() - REOPEN_SECONDS
        for i in self.store.rows("select * from incidents where thread is not null and announced = 1 and (closed is null or closed > ?) and "
                                 "(fires > 1 or tally is not null or id in (select parent from incidents where parent is not null)) order by id", recent):
            text = self.tally(i)
            if text == (i["tally_text"] or ""):
                continue
            try:
                if i["tally"]:
                    self.discord.edit(i["tally"], text or "-# No related alerts any more", i["thread"])
                else:
                    self.store.update(i["id"], tally=self.discord.post(text, i["thread"]))
                self.store.update(i["id"], tally_text=text)
            except (RuntimeError, OSError) as e:
                log.warning("tally of incident %s: %s", i["id"], e)
                if "10008" in str(e):
                    self.store.update(i["id"], tally=None)

    def tally(self, incident):
        parts = []
        if incident["fires"] > 1:
            parts.append(f"🔁 Fired {incident['fires']} times, last <t:{incident['last_fired']:.0f}:f>")
        family = self.store.rows("select * from incidents where parent = ? order by id", incident["id"])
        names = [(mention(c) if c["state"] != "linked" and c["thread"] else f"{c['name']} {c['scope']}".strip()) + (f" ({c['fires']} times)" if c["fires"] > 1 else "")
                 for c in family]
        if names:
            parts.append("🔗 Same cause: " + ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else ""))
        return "-# " + " · ".join(parts) if parts else ""

    def relate(self, incident):
        now = time.time()
        earlier = self.store.rows("select * from incidents where state = 'answered' and id != ? and id != ? and finished > ? and (closed is null or closed > ?)",
                                  incident["id"], incident["previous"] or 0, now - REOPEN_SECONDS, now - RELATED_SECONDS)
        found = related.candidates(incident, earlier)
        if not found:
            return None
        return related.same_cause(incident, found, agent.Model(*self.model, now + related.ASK_SECONDS))

    def work_once(self):
        found = self.store.rows("select * from incidents where state = 'queued' order by severity = 'critical' desc, id limit 1")
        if not found:
            return False
        i = found[0]
        if i["missing_since"] or i["closed"]:
            self.finish(i, "skipped", None)
            return True
        self.store.update(i["id"], state="running", attempts=i["attempts"] + 1)
        if not i["attempts"] and not i["solo"]:
            try:
                parent = self.relate(i)
            except Exception:
                log.exception("incident %s could not be compared", i["id"])
                parent = None
            if parent:
                self.store.update(i["id"], parent=parent["id"])
                log.info("incident %s has the same cause as %s", i["id"], parent["id"])
                if i["severity"] != "critical" or note_of(parent)["urgency"] == "act_now":
                    self.finish(i, "linked", None)
                    return True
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


def mention(incident):
    return f"<#{incident['thread']}>"


def icon(note):
    return "🔴" if note["urgency"] == "act_now" else "🟡"


def thread_name(incident):
    note = json.loads(incident["result"])["note"]
    return f"{icon(note)} {note['action']}" if note else f"⚠️ No triage: {incident['name']}"


def answer(incident, earlier=()):
    result = json.loads(incident["result"])
    note = result["note"]
    if not note:
        return "\n".join([f"⚠️ **Look at this one yourself.**\n{result['error'][:200]}", *earlier])
    lines = [f"{icon(note)} **{note['action']}**", note["why"]]
    if any(e["match"] == "unknown" for e in note["evidence"]):
        lines.append("⚠️ Its evidence contains numbers it never read.")
    lines += earlier
    lines.append("-# 👍 👎 or reply with the real cause")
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
                rows = service.store.rows("select id, name, scope, state, created, finished, closed, fires, parent, previous, up, down from incidents order by id")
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
    jobs = [("poll", POLL_SECONDS, service.poll), ("publish", 10, service.publish), ("connect", POLL_SECONDS, service.connect),
            ("feedback", FEEDBACK_SECONDS, service.feedback)]
    for name, seconds, step in jobs:
        threading.Thread(target=loop, args=(name, seconds, step), daemon=True).start()
    threading.Thread(target=work_loop, args=(service,), daemon=True).start()
    http.server.ThreadingHTTPServer(("", 8080), handler(service)).serve_forever()


if __name__ == "__main__":
    main()
