#!/usr/bin/env python3
import json
import os
import re
import sys

IMMUTABLE_STORAGECLASS_FIELDS = ("provisioner", "parameters", "reclaimPolicy", "volumeBindingMode")
FLUX_KINDS = re.compile(r"^kind:\s*(Kustomization|HelmRelease)\s*$", re.M)
FLUX_FORCE_FIELD = re.compile(r"^\s*(force|replace):\s*[\"']?(true|enabled)[\"']?\s*(#.*)?$", re.M)

ADDITION_RULES = [
    (
        re.compile(r"kustomize\.toolkit\.fluxcd\.io/force"),
        "Flux force annotations delete and recreate resources. Closed PR #1860 would have "
        "recreated four StorageClasses that 58 PVCs depend on.",
    ),
    (
        re.compile(r"lscr\.io/linuxserver|linuxserver/"),
        "LinuxServer.io images are banned (#518). Use the upstream image, pinned to the newest "
        "stable tag verified from its registry.",
    ),
    (
        re.compile(r"waitForVolumeDetach"),
        "tuppr waitForVolumeDetach swaps in tuppr's non-retrying drain and passes --drain=false "
        "to talosctl (enabled in #1448, removed in #1647). Talos owns the node drain.",
    ),
]


def read_existing(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return ""


def proposed_content(tool, tool_input, existing):
    if tool == "Write":
        return tool_input.get("content") or ""
    edits = tool_input.get("edits") if tool == "MultiEdit" else [tool_input]
    content = existing
    for edit in edits or []:
        old = edit.get("old_string") or ""
        new = edit.get("new_string") or ""
        if not old:
            content = new + content
        elif edit.get("replace_all"):
            content = content.replace(old, new)
        else:
            content = content.replace(old, new, 1)
    return content


def documents(content):
    return re.split(r"^---[ \t]*$", content, flags=re.M)


def normalise(line):
    line = re.sub(r"\s+#.*$", "", line).rstrip()
    match = re.match(r"^(\s*[^:]+:\s*)([\"'])(.*)\2$", line)
    if match:
        line = match.group(1) + match.group(3)
    return line.strip()


def top_level_block(document, key):
    lines = document.split("\n")
    block = []
    inside = False
    for line in lines:
        if inside:
            if line and not line[0].isspace() and not line.startswith("#"):
                break
            normalised = normalise(line)
            if normalised and not line.lstrip().startswith("#"):
                block.append(normalised)
        elif re.match(rf"^{key}:", line):
            inside = True
            block.append(normalise(line))
    return sorted(block)


def storageclasses(content):
    found = {}
    for document in documents(content):
        if not re.search(r"^kind:\s*StorageClass\s*$", document, re.M):
            continue
        name = re.search(r"^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+name:\s*[\"']?([^\s\"']+)", document, re.M)
        key = name.group(1) if name else "<unnamed>"
        found[key] = {field: top_level_block(document, field) for field in IMMUTABLE_STORAGECLASS_FIELDS}
    return found


def violations(existing, proposed):
    problems = []
    for pattern, reason in ADDITION_RULES:
        if len(pattern.findall(proposed)) > len(pattern.findall(existing)):
            problems.append(reason)
    if FLUX_KINDS.search(proposed) and len(FLUX_FORCE_FIELD.findall(proposed)) > len(
        FLUX_FORCE_FIELD.findall(existing)
    ):
        problems.append(
            "force or replace on a Flux Kustomization or HelmRelease deletes and recreates "
            "resources it cannot patch."
        )
    before = storageclasses(existing)
    after = storageclasses(proposed)
    for name, fields in before.items():
        if name not in after:
            problems.append(
                f"StorageClass {name} would be removed or renamed. Recreating a StorageClass is a "
                "deletion that every PVC on it depends on."
            )
            continue
        changed = [field for field in IMMUTABLE_STORAGECLASS_FIELDS if fields[field] != after[name][field]]
        if changed:
            problems.append(
                f"StorageClass {name}: {', '.join(changed)} would change. These fields are immutable "
                "and existing volumes keep their old values; per-volume settings belong on the "
                "Longhorn Volume."
            )
    return problems


def main():
    payload = json.load(sys.stdin)
    tool = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    path = tool_input.get("file_path") or ""
    if not re.search(r"\.(ya?ml|ya?ml\.j2|tpl)$", path):
        return
    existing = read_existing(path) if os.path.isfile(path) else ""
    proposed = proposed_content(tool, tool_input, existing)
    problems = violations(existing, proposed)
    if problems:
        print(
            f"BLOCKED edit to {path}:\n  - " + "\n  - ".join(problems)
            + "\nIf the owner wants this change anyway, they make it themselves.",
            file=sys.stderr,
        )
        sys.exit(2)


if __name__ == "__main__":
    main()
