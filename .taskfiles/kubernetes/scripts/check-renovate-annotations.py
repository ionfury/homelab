#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys

ANNOTATION = re.compile(r"#\s*renovate:")
ASSIGNMENT = re.compile(r"^(?P<key>[^#\s=]+)=")
LITERAL_TAG = re.compile(r"""^\s*(?:-\s+)?(?:tag:\s*["']?[^\s"'$#]|(?:image|imageName):\s*["']?[^\s"'$#]+:[^\s"'$#]+["']?\s*(?:#|$))""")
FLOATING = {"latest", "stable", "main", "master", "edge", "nightly"}


def load_json5(path):
    with open(path, encoding="utf-8") as handle:
        lines = [line for line in handle.read().splitlines() if not line.strip().startswith("//")]
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "\n".join(lines)))


def annotation_managers(config):
    managers = []
    for manager in config.get("customManagers") or []:
        patterns = [re.compile(re.sub(r"\(\?<(?=[A-Za-z])", "(?P<", text)) for text in manager.get("matchStrings") or []]
        if not any("renovate:" in pattern.pattern for pattern in patterns):
            continue
        files = [re.compile(text.strip("/")) for text in manager.get("managerFilePatterns") or []]
        managers.append((files, patterns))
    return managers


def tracked_files(root):
    listed = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard", "kubernetes"], capture_output=True, text=True)
    if listed.returncode != 0:
        walked = os.walk(os.path.join(root, "kubernetes"))
        return sorted(os.path.relpath(os.path.join(d, f), root) for d, _, files in walked for f in files)
    return sorted(path for path in listed.stdout.splitlines() if os.path.isfile(os.path.join(root, path)))


def check_file(path, content, patterns):
    errors = []
    lines = content.splitlines()
    for index, line in enumerate(lines):
        start = ANNOTATION.search(line)
        if not start:
            continue
        following = lines[index + 1] if index + 1 < len(lines) else ""
        text = line[start.start():] + "\n" + "\n".join(lines[index + 1:index + 3])
        match = next((m for m in (pattern.match(text) for pattern in patterns) if m), None)
        if not match:
            errors.append(
                f"{path}:{index + 1}: no Renovate manager in .github/renovate.json5 matches this annotation and the "
                f"line after it, so the value is never updated (#1555): {line.strip()} | {following.strip()}"
            )
            continue
        value = match.groupdict().get("currentValue") or ""
        if value.lower() in FLOATING and not match.groupdict().get("currentDigest") and "@sha256:" not in following:
            errors.append(f"{path}:{index + 1}: tracked value {value!r} is a floating tag Renovate cannot compare (#1555)")
    if path.endswith((".yaml", ".yml")):
        for index, line in enumerate(lines):
            if LITERAL_TAG.match(line) and not (index and ANNOTATION.search(lines[index - 1])):
                errors.append(f"{path}:{index + 1}: literal image tag has no '# renovate:' annotation on the line above: {line.strip()}")
    if path.endswith("versions.env"):
        for index, line in enumerate(lines):
            assignment = ASSIGNMENT.match(line)
            if assignment and assignment.group("key").endswith("_version"):
                if not (index and ANNOTATION.search(lines[index - 1])):
                    errors.append(f"{path}:{index + 1}: {assignment.group('key')} has no '# renovate:' annotation on the line above")
    return errors


def main():
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <repo-root>", file=sys.stderr)
        return 2
    root = sys.argv[1]
    managers = annotation_managers(load_json5(os.path.join(root, ".github", "renovate.json5")))
    errors = []
    checked = 0
    for path in tracked_files(root):
        patterns = [pattern for files, group in managers if any(f.search(path) for f in files) for pattern in group]
        with open(os.path.join(root, path), encoding="utf-8", errors="replace") as handle:
            content = handle.read()
        if not path.endswith((".yaml", ".yml", "versions.env")) and not ANNOTATION.search(content):
            continue
        checked += 1
        if not patterns and ANNOTATION.search(content):
            errors.append(f"{path}: has '# renovate:' annotations but no Renovate annotation manager covers this file")
            continue
        errors.extend(check_file(path, content, patterns))
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"Renovate annotations match a manager in {checked} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
