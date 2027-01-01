import json
import os
import re
import time
import urllib.error
import urllib.request

import tools

HERE = os.path.dirname(os.path.abspath(__file__))
CONTEXT = 32768
MAX_CALLS = 25
INVESTIGATE_SECONDS = 720
TOTAL_SECONDS = 870
SAMPLING = {"temperature": 1, "top_p": 0.95, "top_k": 20}
CATEGORIES = ["bad_change", "capacity", "storage_fault", "network", "credentials", "app_fault", "backup", "node_fault", "alert_rule",
              "expected_or_accepted", "unknown"]
NOTE = {
    "summary": str, "component": str, "category": CATEGORIES, "cause": str, "cause_status": ["confirmed", "likely", "unknown"],
    "evidence": list, "urgency": ["act_now", "act_soon"], "urgency_reason": str, "next_step": str, "unknowns": str,
    "confidence": ["high", "medium", "low"], "escalate": bool,
}
FACT = re.compile(r"[a-z0-9][a-z0-9_.:/@+-]*[a-z0-9]|[0-9]")
NUMBER = re.compile(r"\d+(?:\.\d+)?(?:e[+-]?\d+)?")
RESOLUTION = {"resolution": ["fix_cause", "fix_alert", "silence"], "resolution_reason": str}
BRIEF = {"action": str, "why": str}
LIMITS = {"action": 95, "why": 130}


class OutOfTime(Exception):
    pass


def prompt(name):
    with open(f"{HERE}/{name}.txt") as f:
        return f.read()


class Model:
    def __init__(self, url, key, deadline):
        self.url = url
        self.key = key
        self.deadline = deadline
        self.tokens = 0

    def chat(self, messages, tool_specs=None, think=True, max_tokens=4000):
        body = {"model": "strata", "messages": messages, "stream": False, "max_tokens": max_tokens, **SAMPLING}
        if tool_specs:
            body["tools"] = tool_specs
        if not think:
            body["reasoning_effort"] = "none"
        headers = {"Content-Type": "application/json", "Authorization": "Bearer " + self.key}
        while True:
            left = self.deadline - time.time()
            if left <= 5:
                raise OutOfTime("The time limit passed before the model finished.")
            try:
                request = urllib.request.Request(self.url + "/v1/chat/completions", data=json.dumps(body).encode(), headers=headers)
                with urllib.request.urlopen(request, timeout=left) as response:
                    reply = json.load(response)
                break
            except urllib.error.HTTPError as e:
                if e.code not in (502, 503):
                    raise RuntimeError(f"The model server answered HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from e
            except TimeoutError as e:
                raise OutOfTime("The model did not answer before the time limit.") from e
            except (urllib.error.URLError, ConnectionError):
                pass
            time.sleep(10)
        usage = reply.get("usage") or {}
        self.tokens = usage.get("prompt_tokens", 0) + usage.get("completion_tokens", 0)
        return reply["choices"][0]["message"]


def assistant_message(reply):
    message = {"role": "assistant", "content": reply.get("content") or ""}
    if reply.get("reasoning_content"):
        message["reasoning_content"] = reply["reasoning_content"]
    if reply.get("tool_calls"):
        message["tool_calls"] = reply["tool_calls"]
    return message


def parse(text, fields):
    answer = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)
    for key, kind in fields.items():
        if key not in answer:
            raise ValueError(f"missing {key}")
        if isinstance(kind, list) and answer[key] not in kind:
            raise ValueError(f"{key} is not one of {kind}")
        if kind in (list, bool, int) and type(answer[key]) is not kind:
            raise ValueError(f"{key} has the wrong type")
        if kind is str and not isinstance(answer[key], str):
            answer[key] = json.dumps(answer[key])
    for key, limit in LIMITS.items():
        if key in fields and len(answer[key]) > limit:
            raise ValueError(f"{key} is longer than {limit} characters")
    for key in ("cause", "next_step", "action", "why"):
        if key in fields and sum(c.isalpha() for c in answer[key]) < 5:
            raise ValueError(f"{key} is empty")
    return answer


def ask(model, messages, fields):
    problem = ""
    for attempt in range(3):
        reply = model.chat(messages, think=attempt > 0, max_tokens=6000 if attempt else 4000)
        try:
            return parse(reply.get("content") or "", fields)
        except ValueError as e:
            problem = str(e)
    raise RuntimeError(f"The model did not give a usable answer: {problem}")


def shorten(text, limit):
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def brief(model, messages, note):
    messages = messages + [{"role": "user", "content": prompt("brief").strip()}]
    try:
        return ask(model, messages, BRIEF)
    except (OutOfTime, RuntimeError):
        return {"action": shorten(note["next_step"], LIMITS["action"]), "why": shorten(note["cause"], LIMITS["why"])}


def plain(text):
    return re.sub(r"[\s\"'`\\]+", " ", str(text)).strip().lower()


def unknown_numbers(quote, seen, seen_numbers):
    facts = [t for t in FACT.findall(quote) if any(c.isdigit() for c in t)]
    return [t for t in facts if t not in seen and not set(NUMBER.findall(t)) <= seen_numbers]


def check_quotes(note, messages):
    seen = plain("\n".join(m["content"] for m in messages if m["role"] in ("user", "tool")))
    seen_numbers = set(NUMBER.findall(seen))
    checked = []
    for item in note["evidence"][:5]:
        if not isinstance(item, dict) or not item.get("quote"):
            continue
        quote = plain(item["quote"])
        match = "exact" if quote in seen else "unknown" if unknown_numbers(quote, seen, seen_numbers) else "reworded"
        checked.append({"quote": str(item["quote"]), "shows": str(item.get("shows", "")), "match": match})
    note["evidence"] = checked


def investigate(alerts, gateway, repo, model_url, model_key):
    started = time.time()
    box = tools.Toolbox(alerts, started, gateway, repo)
    model = Model(model_url, model_key, started + TOTAL_SECONDS)
    listing = "\n".join(json.dumps(a["labels"]) + "\n  " + a["description"] for a in alerts)
    messages = [
        {"role": "system", "content": prompt("system")},
        {"role": "user", "content": f"Investigation time: {tools.iso(started)} (treat this as now).\n\nALERTS FIRING:\n{listing}\n\nBRIEFING\n{box.briefing()}"},
    ]
    result = {"messages": messages, "note": None, "error": None, "calls": 0, "stop": "model"}
    try:
        explore(model, box, messages, result, started)
        messages.append({"role": "user", "content": prompt("note").strip()})
        note = ask(model, messages, NOTE)
        messages.append({"role": "assistant", "content": json.dumps(note)})
        messages.append({"role": "user", "content": prompt("resolution").strip()})
        resolution = ask(model, messages, RESOLUTION)
        note.update(resolution)
        check_quotes(note, messages[:-3])
        messages.append({"role": "assistant", "content": json.dumps(resolution)})
        note.update(brief(model, messages, note))
        result["note"] = note
    except (OutOfTime, RuntimeError) as e:
        result["error"] = str(e)
    result["seconds"] = round(time.time() - started)
    return result


def explore(model, box, messages, result, started):
    done = set()
    while True:
        message = assistant_message(model.chat(messages, tools.SPEC))
        messages.append(message)
        size = model.tokens
        for call in message.get("tool_calls") or []:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            key = name + json.dumps(args, sort_keys=True)
            result["calls"] += 1
            if key in done:
                output = "You already ran this exact call. The result is above. Try something different or finish."
            else:
                output = box.call(name, args)
                done.add(key)
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": output})
            size += len(output) // 3
        if size > CONTEXT * 0.8 - 1500:
            result["stop"] = "context"
            return
        if result["calls"] >= MAX_CALLS or time.time() - started > INVESTIGATE_SECONDS:
            result["stop"] = "limit"
            return
        if not message.get("tool_calls"):
            return
