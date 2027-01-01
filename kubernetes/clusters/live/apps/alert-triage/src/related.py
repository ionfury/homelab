import json
import re

import agent
import tools

ASK_SECONDS = 60
MOST = 3
KINDS = {
    "deployment": ("workload", 3), "statefulset": ("workload", 3), "daemonset": ("workload", 3), "job_name": ("workload", 3), "pod": ("workload", 3),
    "canary_name": ("workload", 3), "name": ("workload", 3), "persistentvolumeclaim": ("volume", 3), "pvc": ("volume", 3), "volume": ("volume", 3),
    "node": ("node", 2), "kubernetes_node": ("node", 2), "disk": ("disk", 2),
    "namespace": ("namespace", 1), "exported_namespace": ("namespace", 1), "canary_namespace": ("namespace", 1), "pvc_namespace": ("namespace", 1),
}
SHARED_NAMESPACES = {"monitoring"}
REPORTERS = {"kube-state-metrics", "flux-operator", "canary-checker"}
FIELDS = {"reason": str, "same_cause_as": int}


def subjects(alerts):
    found = {}
    for a in alerts:
        for key, value in a["labels"].items():
            if key not in KINDS or not value:
                continue
            kind, weight = KINDS[key]
            if kind == "namespace" and value in SHARED_NAMESPACES:
                continue
            if key == "pod":
                value = tools.workload(value)
                if value in REPORTERS:
                    continue
            found[kind, re.sub(r"-\d{6,}$", "", value)] = weight
    return found


def candidates(incident, earlier):
    mine = subjects(json.loads(incident["alerts"]))
    ranked = []
    for e in earlier:
        note = json.loads(e["result"])["note"]
        theirs = subjects(json.loads(e["alerts"]))
        text = (note["component"] + " " + note["cause"]).lower()
        named = any(kind != "namespace" and len(value) > 4 and value.lower() in text for kind, value in mine)
        score = sum(weight for s, weight in mine.items() if s in theirs) + 2 * named
        if score:
            ranked.append((score, e["id"], e))
    return [e for _, _, e in sorted(ranked, key=lambda r: r[:2], reverse=True)[:MOST]]


def listing(alerts):
    return "\n".join(json.dumps({k: v for k, v in a["labels"].items() if not k.startswith("prometheus")}) + "\n  " + a["description"][:400] for a in alerts[:5])


def same_cause(incident, found, model):
    parts = []
    for number, e in enumerate(found, 1):
        note = json.loads(e["result"])["note"]
        parts.append(f"EARLIER FINDING {number}: {e['name']}, began {tools.iso(e['created'])}" + (f", cleared {tools.iso(e['closed'])}" if e["closed"] else ", still firing")
                     + f"\n{listing(json.loads(e['alerts']))}\nCause ({note['cause_status']}): {note['cause'][:900]}\nFix: {note['next_step'][:400]}")
    messages = [{"role": "system", "content": agent.prompt("related").strip()},
                {"role": "user", "content": "\n\n".join(parts) + f"\n\nNEW ALERT: {incident['name']}, began {tools.iso(incident['created'])}\n{listing(json.loads(incident['alerts']))}"}]
    answer = agent.ask(model, messages, FIELDS)
    number = answer["same_cause_as"]
    return found[number - 1] if 1 <= number <= len(found) else None
