import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://discord.com/api/v10"
LIMIT = 2000
BRACKETS = str.maketrans("[]", "()")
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


class Discord:
    def __init__(self, token, channel):
        self.token = token
        self.channel = channel
        self.guild = None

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

    def reply(self, message, text):
        body = {**self.message(text), "message_reference": {"message_id": message, "fail_if_not_exists": False}}
        return self.request("POST", f"/channels/{self.channel}/messages", body)["id"]

    def edit(self, message, text, channel):
        path = f"/channels/{channel}/messages/{message}"
        try:
            self.request("PATCH", path, self.message(text))
        except RuntimeError as e:
            if "50083" not in str(e):
                raise
            self.request("PATCH", f"/channels/{channel}", {"archived": False})
            self.request("PATCH", path, self.message(text))

    def link(self, thread, text):
        try:
            self.guild = self.guild or self.request("GET", f"/channels/{self.channel}")["guild_id"]
        except (RuntimeError, OSError, KeyError):
            return f"<#{thread}>"
        shown = redact(text).replace("[hidden]", "… ").translate(BRACKETS)
        return f"[{shown}](https://discord.com/channels/{self.guild}/{thread})"

    def thread(self, message, name):
        return self.request("POST", f"/channels/{self.channel}/messages/{message}/threads", {"name": redact(name)[:100], "auto_archive_duration": 10080})["id"]

    def react(self, message, emoji, channel=None):
        self.request("PUT", f"/channels/{channel or self.channel}/messages/{message}/reactions/{urllib.parse.quote(emoji)}/@me")

    def messages(self, channel=None):
        return self.request("GET", f"/channels/{channel or self.channel}/messages?limit=100")

    def alert_post(self, name, texts, namespace, since, taken):
        for m in self.messages():
            if not m.get("thread") and m["id"] not in taken and sent_at(m["id"]) >= since and matches(m, name, texts, namespace):
                return m["id"]
        return None


def matches(message, name, texts, namespace):
    title = re.compile(r"FIRING.*: " + re.escape(name) + r" \[")
    for e in message.get("embeds") or []:
        text = e.get("description") or ""
        if namespace and "`ns/" in text and f"`ns/{namespace}`" not in text:
            continue
        if message.get("webhook_id") and title.search(e.get("title") or "") and any(t in text for t in texts if t):
            return True
    return False


def sent_at(snowflake):
    return ((int(snowflake) >> 22) + 1420070400000) / 1000


def wait_seconds(error, detail, attempt):
    if error.code == 429:
        try:
            return min(60, float(json.loads(detail)["retry_after"]) + 0.5)
        except (ValueError, KeyError, TypeError):
            pass
    return 2 ** attempt
