#!/usr/bin/env python3
"""Move a legacy live release into kubernetes/clusters/live/apps/<app>/ and prove the move is a no-op.

migrate APP...   rewrite the tree for each app, then run check
check APP...     compare the working tree against --ref (default origin/main)
"""

import argparse
import io
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

import yaml

LIVE = "kubernetes/clusters/live"
LEGACY_RSET = f"{LIVE}/resourcesets/helm-charts.yaml"
CHARTS_KUST = f"{LIVE}/charts/kustomization.yaml"
CONFIG_KUST = f"{LIVE}/config/kustomization.yaml"
APPS_RSET = f"{LIVE}/apps/apps-resourceset.yaml"
PRUNE_KEYS = ("kustomize.toolkit.fluxcd.io/prune", "fluxcd.controlplane.io/prune")
OWNER_LABEL_PREFIX = "resourceset.fluxcd.controlplane.io/"
ALLOWED_KUST_KEYS = {"apiVersion", "kind", "resources", "commonAnnotations"}


class MigrationError(Exception):
    pass


def run(cmd, cwd):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise MigrationError(f"{' '.join(cmd)} failed:\n{result.stderr.strip()}")
    return result.stdout


def load_docs(text):
    return [d for d in yaml.safe_load_all(text) if d]


def legacy_input(root, app, ref=None):
    text = git_show(root, ref, LEGACY_RSET) if ref else (root / LEGACY_RSET).read_text()
    for item in yaml.safe_load(text)["spec"]["inputs"]:
        if item["name"] == app:
            return item
    raise MigrationError(f"{app}: no input in {LEGACY_RSET}" + (f" at {ref}" if ref else ""))


def git_show(root, ref, path):
    return run(["git", "show", f"{ref}:{path}"], root)


def git_path_exists(root, ref, path):
    return subprocess.run(["git", "cat-file", "-e", f"{ref}:{path}"], cwd=root, capture_output=True).returncode == 0


def export_dir(root, ref, path, dest):
    data = subprocess.run(["git", "archive", ref, path], cwd=root, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(dest, filter="data")
    return pathlib.Path(dest) / path


def helmrepository_text(app, chart):
    lines = [
        "---",
        "apiVersion: source.toolkit.fluxcd.io/v1",
        "kind: HelmRepository",
        "metadata:",
        f"  name: {app}",
        "  namespace: flux-system",
        "spec:",
        "  interval: 10m",
    ]
    if chart["url"].startswith("oci://"):
        lines.append("  type: oci")
    lines.append(f"  url: {chart['url']}")
    return "\n".join(lines) + "\n"


def values_block(values_text):
    body = [line for line in values_text.splitlines() if line.strip() != "---"]
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    if yaml.safe_load("\n".join(body)) is None:
        return ["  values: {}"]
    return ["  values:"] + [f"    {line}" if line.strip() else "" for line in body]


def helmrelease_text(app, item, values_text):
    lines = [
        "---",
        "apiVersion: helm.toolkit.fluxcd.io/v2",
        "kind: HelmRelease",
        "metadata:",
        f"  name: {app}",
        "  namespace: flux-system",
        "spec:",
    ]
    deps = item.get("dependsOn") or []
    if deps:
        lines.append("  dependsOn:")
        lines += [f"    - name: {d}" for d in deps]
    lines += [
        "  chart:",
        "    spec:",
        f"      chart: {item['chart']['name']}",
        f"      version: \"{item['chart']['version']}\"",
        "      interval: 10m",
        "      sourceRef:",
        "        kind: HelmRepository",
        f"        name: {app}",
        "  install:",
        "    createNamespace: false",
        "    strategy:",
        "      name: RetryOnFailure",
        "    timeout: 10m",
        "  interval: 10m",
        "  maxHistory: 3",
        f"  releaseName: {app}",
        f"  targetNamespace: {item['namespace']}",
        "  uninstall:",
        "    keepHistory: false",
        "  upgrade:",
        "    crds: CreateReplace",
        "    strategy:",
        "      name: RetryOnFailure",
        "    timeout: 10m",
    ]
    if not item.get("driftDetectionDisabled"):
        lines += ["  driftDetection:", "    mode: enabled"]
    lines.append("  valuesFrom: []")
    lines += values_block(values_text)
    return "\n".join(lines) + "\n"


def kustomization_text(resources):
    lines = [
        "---",
        "# yaml-language-server: $schema=https://json.schemastore.org/kustomization",
        "apiVersion: kustomize.config.k8s.io/v1beta1",
        "kind: Kustomization",
        "commonAnnotations:",
        *[f"  {k}: disabled" for k in PRUNE_KEYS],
        "resources:",
        *[f"  - {r}" for r in resources],
    ]
    return "\n".join(lines) + "\n"


def remove_line(path, pattern, app):
    lines = path.read_text().splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if re.fullmatch(pattern, line.rstrip("\n"))]
    if len(hits) != 1:
        raise MigrationError(f"{app}: expected one line matching {pattern!r} in {path}, found {len(hits)}")
    del lines[hits[0]]
    path.write_text("".join(lines))


def remove_legacy_input(path, app):
    lines = path.read_text().splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip("\n") == f"    - name: {app}"]
    if len(starts) != 1:
        raise MigrationError(f"{app}: expected one input block in {path}, found {len(starts)}")
    start = starts[0]
    end = start + 1
    while end < len(lines) and lines[end].startswith("      "):
        end += 1
    del lines[start:end]
    path.write_text("".join(lines))


def add_apps_input(path, app, deps):
    lines = path.read_text().splitlines(keepends=True)
    anchor = [i for i, line in enumerate(lines) if line.rstrip("\n") == "  resourcesTemplate: |"]
    if len(anchor) != 1:
        raise MigrationError(f"{path}: resourcesTemplate anchor not found")
    if any(line.rstrip("\n") == f"    - name: {app}" for line in lines[: anchor[0]]):
        raise MigrationError(f"{app}: already registered in {path}")
    block = [
        f"    - name: {app}\n",
        f"      path: {LIVE}/apps/{app}\n",
        f"      dependsOn: [{', '.join(deps)}]\n",
    ]
    lines[anchor[0] : anchor[0]] = block
    path.write_text("".join(lines))


def config_registered(root, app):
    entries = yaml.safe_load((root / CONFIG_KUST).read_text()).get("resources", [])
    return app in entries


def migrate(root, app):
    item = legacy_input(root, app)
    if item["namespace"] != app:
        raise MigrationError(f"{app}: shares namespace {item['namespace']}; shared namespaces need a base folder first")
    app_dir = root / LIVE / "apps" / app
    if app_dir.exists():
        raise MigrationError(f"{app}: {app_dir} already exists")
    config_dir = root / LIVE / "config" / app
    resources = []
    if config_dir.exists():
        if not config_registered(root, app):
            raise MigrationError(f"{app}: config/{app} exists but is not listed in {CONFIG_KUST}")
        kust = yaml.safe_load((config_dir / "kustomization.yaml").read_text())
        extra = set(kust) - ALLOWED_KUST_KEYS
        if extra:
            raise MigrationError(f"{app}: config/{app}/kustomization.yaml has {sorted(extra)}; migrate by hand")
        resources = list(kust.get("resources", []))
        run(["git", "mv", str(config_dir.relative_to(root)), str(app_dir.relative_to(root))], root)
        remove_line(root / CONFIG_KUST, rf"\s*- {re.escape(app)}", app)
    else:
        app_dir.mkdir(parents=True)

    values_path = root / LIVE / "charts" / f"{app}.yaml"
    (app_dir / "helmrepository.yaml").write_text(helmrepository_text(app, item["chart"]))
    (app_dir / "helmrelease.yaml").write_text(helmrelease_text(app, item, values_path.read_text()))
    (app_dir / "kustomization.yaml").write_text(kustomization_text(resources + ["helmrepository.yaml", "helmrelease.yaml"]))

    run(["git", "rm", "-q", str(values_path.relative_to(root))], root)
    remove_line(root / CHARTS_KUST, rf"\s*- {re.escape(app)}\.yaml", app)
    remove_legacy_input(root / LEGACY_RSET, app)
    add_apps_input(root / APPS_RSET, app, item.get("dependsOn") or [])
    run(["git", "add", "-A", str((root / LIVE).relative_to(root))], root)


def strip_prune(obj):
    meta = obj.get("metadata", {})
    annotations = meta.get("annotations")
    if annotations is not None:
        for k in PRUNE_KEYS:
            annotations.pop(k, None)
        if not annotations:
            meta.pop("annotations")
    labels = meta.get("labels")
    if labels is not None:
        for k in [k for k in labels if k.startswith(OWNER_LABEL_PREFIX)]:
            labels.pop(k)
        if not labels:
            meta.pop("labels")
    return obj


def key(obj):
    meta = obj.get("metadata", {})
    return (obj.get("kind"), meta.get("namespace", ""), meta.get("name"))


def check(root, app, ref):
    problems = []
    old_item = legacy_input(root, app, ref)

    with tempfile.TemporaryDirectory() as tmp:
        rset = pathlib.Path(tmp) / "legacy.yaml"
        rset.write_text(git_show(root, ref, LEGACY_RSET))
        old_objs = {key(o): strip_prune(o) for o in load_docs(run(["flux-operator", "build", "rset", "-f", str(rset)], root))}
        old_config = {}
        if git_path_exists(root, ref, f"{LIVE}/config/{app}"):
            config_dir = export_dir(root, ref, f"{LIVE}/config/{app}", tmp)
            old_config = {key(o): strip_prune(o) for o in load_docs(run(["kustomize", "build", str(config_dir)], root))}

    old_values = yaml.safe_load(git_show(root, ref, f"{LIVE}/charts/{app}.yaml")) or {}
    new_objs = {key(o): strip_prune(o) for o in load_docs(run(["kustomize", "build", f"{LIVE}/apps/{app}"], root))}

    for kind in ("HelmRelease", "HelmRepository"):
        k = (kind, "flux-system", app)
        if k not in old_objs:
            problems.append(f"{kind} {app} missing from legacy render at {ref}")
            continue
        if k not in new_objs:
            problems.append(f"{kind} {app} missing from apps/{app}")
            continue
        old, new = old_objs[k], new_objs.pop(k)
        if kind == "HelmRelease":
            old["spec"].pop("valuesFrom", None)
            if new["spec"].pop("valuesFrom", None) != []:
                problems.append("new HelmRelease must declare valuesFrom: []")
            new_values = new["spec"].pop("values", None) or {}
            if new_values != old_values:
                problems.append("HelmRelease values differ from legacy charts file")
        if old != new:
            problems.append(f"{kind} differs from legacy render:\n  old: {old}\n  new: {new}")

    if old_config != new_objs:
        missing = sorted(set(old_config) - set(new_objs))
        added = sorted(set(new_objs) - set(old_config))
        changed = sorted(k for k in set(old_config) & set(new_objs) if old_config[k] != new_objs[k])
        problems.append(f"config objects differ: missing={missing} added={added} changed={changed}")

    apps_inputs = {i["name"]: i for i in yaml.safe_load((root / APPS_RSET).read_text())["spec"]["inputs"]}
    if app not in apps_inputs:
        problems.append(f"no input in {APPS_RSET}")
    elif (apps_inputs[app].get("dependsOn") or []) != (old_item.get("dependsOn") or []):
        problems.append(f"dependsOn {apps_inputs[app].get('dependsOn')} != legacy {old_item.get('dependsOn')}")

    if any(i["name"] == app for i in yaml.safe_load((root / LEGACY_RSET).read_text())["spec"]["inputs"]):
        problems.append(f"still registered in {LEGACY_RSET}")
    if (root / LIVE / "charts" / f"{app}.yaml").exists():
        problems.append(f"charts/{app}.yaml still exists")
    if f"{app}.yaml" in yaml.safe_load((root / CHARTS_KUST).read_text())["configMapGenerator"][0]["files"]:
        problems.append("still listed in the cluster-values generator")
    if config_registered(root, app):
        problems.append(f"still listed in {CONFIG_KUST}")

    stale = subprocess.run(
        ["git", "grep", "-n", "-E", rf"(config/{re.escape(app)}/|charts/{re.escape(app)}\.yaml)", "--", ".", ":!*.md"],
        cwd=root, capture_output=True, text=True,
    ).stdout.strip()
    if stale:
        problems.append(f"stale references to the legacy paths:\n{stale}")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["migrate", "check"])
    parser.add_argument("apps", nargs="+")
    parser.add_argument("--root", default=".")
    parser.add_argument("--ref", default="origin/main")
    args = parser.parse_args()
    root = pathlib.Path(args.root).resolve()

    failed = False
    for app in args.apps:
        try:
            if args.mode == "migrate":
                migrate(root, app)
            problems = check(root, app, args.ref)
        except MigrationError as err:
            problems = [str(err)]
        if problems:
            failed = True
            print(f"RED {app}")
            for p in problems:
                print(f"  {p}")
        else:
            print(f"GREEN {app}: HelmRelease, HelmRepository, values and config objects match {args.ref}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
