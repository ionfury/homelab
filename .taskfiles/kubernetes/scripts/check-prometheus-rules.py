#!/usr/bin/env python3
import glob
import os
import subprocess
import sys
import tempfile

import yaml

from manifests import load_dir


def rule_documents(directories):
    seen = set()
    for directory in directories:
        for document in load_dir(directory):
            if document["kind"] != "PrometheusRule":
                continue
            metadata = document.get("metadata") or {}
            key = (metadata.get("namespace"), metadata.get("name"))
            if key in seen:
                continue
            seen.add(key)
            yield key, document


def main():
    if len(sys.argv) < 2:
        print(f"usage: {sys.argv[0]} <manifests-dir> [<manifests-dir> ...]", file=sys.stderr)
        return 2
    directories = []
    for root in sys.argv[1:]:
        directories.append(root)
        directories.extend(sorted(path for path in glob.glob(os.path.join(root, "*")) if os.path.isdir(path)))

    with tempfile.TemporaryDirectory(prefix="promrules-") as workdir:
        files = []
        for (namespace, name), document in rule_documents(directories):
            groups = (document.get("spec") or {}).get("groups") or []
            path = os.path.join(workdir, f"{namespace or 'default'}__{name}.yaml")
            with open(path, "w", encoding="utf-8") as handle:
                yaml.safe_dump({"groups": groups}, handle, sort_keys=False)
            files.append(path)
        if not files:
            print("ERROR: no PrometheusRule resources found", file=sys.stderr)
            return 1
        result = subprocess.run(["promtool", "check", "rules", *files], capture_output=True, text=True)
        output = (result.stdout + result.stderr).replace(workdir + os.sep, "")
        if result.returncode != 0:
            print(output, file=sys.stderr)
            return 1
    print(f"promtool check rules passed for {len(files)} PrometheusRule resources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
