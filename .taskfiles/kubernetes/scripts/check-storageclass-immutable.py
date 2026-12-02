#!/usr/bin/env python3
import os
import subprocess
import sys

import yaml

from manifests import Loader

IMMUTABLE_FIELDS = ("provisioner", "parameters", "reclaimPolicy", "volumeBindingMode")


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True)


def storage_classes(contents_by_path):
    classes = {}
    for path, content in contents_by_path.items():
        try:
            documents = list(yaml.load_all(content, Loader=Loader))
        except yaml.YAMLError as error:
            print(f"ERROR: cannot parse {path}: {error}", file=sys.stderr)
            sys.exit(1)
        for document in documents:
            if isinstance(document, dict) and document.get("kind") == "StorageClass":
                name = (document.get("metadata") or {}).get("name")
                classes[name] = (path, {field: document.get(field) for field in IMMUTABLE_FIELDS})
    return classes


def base_contents(root, ref, pathspec):
    listed = git(root, "grep", "-l", "kind: StorageClass", ref, "--", pathspec)
    contents = {}
    for line in listed.stdout.splitlines():
        path = line.split(":", 1)[1]
        contents[path] = git(root, "show", f"{ref}:{path}").stdout
    return contents


def tree_contents(root, pathspec):
    contents = {}
    for directory, _, files in os.walk(os.path.join(root, pathspec)):
        for name in files:
            if not name.endswith((".yaml", ".yml")):
                continue
            path = os.path.join(directory, name)
            with open(path, encoding="utf-8") as handle:
                content = handle.read()
            if "kind: StorageClass" in content:
                contents[os.path.relpath(path, root)] = content
    return contents


def differences(field, old, new):
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(set(old) | set(new))
        return [f"{field}.{key}: {old.get(key)!r} -> {new.get(key)!r}" for key in keys if old.get(key) != new.get(key)]
    return [f"{field}: {old!r} -> {new!r}"] if old != new else []


def main():
    if len(sys.argv) not in (3, 4):
        print(f"usage: {sys.argv[0]} <repo-root> <base-ref> [<tree-root>]", file=sys.stderr)
        return 2
    root, ref = sys.argv[1], sys.argv[2]
    tree = sys.argv[3] if len(sys.argv) == 4 else root
    if git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").returncode != 0:
        print(f"ERROR: base ref {ref} not found; run 'git fetch origin main' first", file=sys.stderr)
        return 1
    before = storage_classes(base_contents(root, ref, "kubernetes"))
    after = storage_classes(tree_contents(tree, "kubernetes"))
    errors = []
    for name, (path, fields) in sorted(after.items()):
        if name not in before:
            continue
        _, old = before[name]
        for field in IMMUTABLE_FIELDS:
            for change in differences(field, old[field], fields[field]):
                errors.append(
                    f"StorageClass {name} ({path}) changes immutable {change}. "
                    "Flux cannot apply this in place; the only path is deleting and recreating a class that existing PVCs "
                    "reference (closed #1860 tried a force recreate). "
                    "Create a StorageClass with a new name instead."
                )
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"{len(after)} StorageClasses keep their immutable fields relative to {ref}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
