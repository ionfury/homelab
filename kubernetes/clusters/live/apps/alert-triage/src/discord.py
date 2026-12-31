import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"
LIMIT = 2000
SECRETS = [
    (re.compile(r"(?i)\b(bearer|basic|token)\s+[\w.~+/=-]{16,}"), r"\1 [hidden]"),
    (re.compile(r"(?i)\b([\w-]*(?:password|passwd|secret|api[_-]?key|token)[\"']?\s*[=:]\s*[\"']?)[^\s\"',;&}]{6,}"), r"\1[hidden]"),
    (re.compile(r"\beyJ[\w-]+\.[\w-]+\.[\w-]*"), "[hidden]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[hidden]"),
    (re.compile(r"://([^/\s:@]+):[^/\s@]+@"), r"://\1:[hidden]@"),
    (re.compile(r"(?i)(discord(?:app)?\.com/api/webhooks/)\S+"), r"\1[hidden]"),
]


def redact(text):
    for pattern, replacement in SECRETS:
        text = pattern.sub(replacement, text)
    return text


def pieces(text):
    out = [""]
    for line in text.split("\n"):
        while len(line) > LIMIT:
            out.append(line[:LIMIT])
            line = line[LIMIT:]
        if len(out[-1]) + len(line) + 1 > LIMIT:
            out.append("")
        out[-1] += ("\n" if out[-1] else "") + line
    return [p for p in out if p.strip()]


class Discord:
    def __init__(self, token, channel):
        self.token = token
        self.channel = channel

    def request(self, method, path, body=None):
        headers = {"Authorization": "Bot " + self.token, "User-Agent": "DiscordBot (https://github.com/ionfury/homelab, 1)"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        for attempt in range(5):
            try:
                with urllib.request.urlopen(urllib.request.Request(API + path, data=data, headers=headers, method=method), timeout=30) as r:
                    text = r.read()
                    return json.loads(text) if text else None
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")
                if attempt == 4 or (e.code != 429 and e.code < 500):
                    raise RuntimeError(f"Discord {method} answered HTTP {e.code}: {detail[:300]}") from e
                time.sleep(wait_seconds(e, detail, attempt))
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                if attempt == 4:
                    raise
                time.sleep(2 ** attempt)

    def message(self, text):
        return {"content": redact(text)[:LIMIT], "allowed_mentions": {"parse": []}, "flags": 4}

    def post(self, text, channel=None):
        return self.request("POST", f"/channels/{channel or self.channel}/messages", self.message(text))["id"]

    def post_long(self, text, channel):
        for piece in pieces(redact(text)):
            self.post(piece, channel)

    def thread(self, message, name):
        return self.request("POST", f"/channels/{self.channel}/messages/{message}/threads", {"name": redact(name)[:100], "auto_archive_duration": 10080})["id"]

    def react(self, message, emoji, channel=None):
        self.request("PUT", f"/channels/{channel or self.channel}/messages/{message}/reactions/{urllib.parse.quote(emoji)}/@me")

    def messages(self, channel=None):
        return self.request("GET", f"/channels/{channel or self.channel}/messages?limit=100")

    def alert_post(self, name, texts, since, taken):
        title = re.compile(r"FIRING.*: " + re.escape(name) + r" \[")
        for m in self.messages():
            if not m.get("webhook_id") or m.get("thread") or m["id"] in taken or sent_at(m["id"]) < since:
                continue
            for e in m.get("embeds") or []:
                if title.search(e.get("title") or "") and any(t in (e.get("description") or "") for t in texts if t):
                    return m["id"]
        return None


def sent_at(snowflake):
    return ((int(snowflake) >> 22) + 1420070400000) / 1000


def wait_seconds(error, detail, attempt):
    if error.code == 429:
        try:
            return min(60, float(json.loads(detail)["retry_after"]) + 0.5)
        except (ValueError, KeyError, TypeError):
            pass
    return 2 ** attempt
