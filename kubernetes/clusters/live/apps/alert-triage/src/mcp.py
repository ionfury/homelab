import json
import os
import threading
import urllib.error
import urllib.request


class ToolError(ValueError):
    pass


class Gateway:
    def __init__(self, url, key):
        self.url = url
        self.key = key
        self.session = None
        self.counter = 0
        self.lock = threading.Lock()

    def post(self, body, timeout=90):
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": "Bearer " + self.key,
        }
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        request = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            self.session = response.headers.get("Mcp-Session-Id") or self.session
            if "id" not in body:
                return None
            if "text/event-stream" not in response.headers.get("Content-Type", ""):
                return json.load(response)
            for raw in response:
                line = raw.decode().strip()
                if line.startswith("data:"):
                    message = json.loads(line[5:])
                    if message.get("id") == body["id"]:
                        return message
        raise ConnectionError("the MCP gateway closed the stream without a reply")

    def rpc(self, method, params):
        self.counter += 1
        return self.post({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params})

    def connect(self):
        self.session = None
        self.rpc("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "alert-triage", "version": "1"},
        })
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, name, **arguments):
        with self.lock:
            for attempt in range(3):
                try:
                    if not self.session:
                        self.connect()
                    reply = self.rpc("tools/call", {"name": name, "arguments": arguments})
                    break
                except (urllib.error.URLError, ConnectionError, TimeoutError):
                    self.session = None
                    if attempt == 2:
                        raise
        if "error" in reply:
            raise ToolError(reply["error"].get("message", "unknown error"))
        text = "\n".join(c.get("text", "") for c in reply["result"].get("content", []))
        if reply["result"].get("isError"):
            raise ToolError(text)
        return json.loads(text)


def from_env():
    return Gateway(os.environ["MCP_URL"], os.environ["MCP_KEY"])
