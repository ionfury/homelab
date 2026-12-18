#!/usr/bin/env python3
"""Move a legacy live release into kubernetes/clusters/live/apps/<app>/ and prove the move is a no-op.

migrate APP...              rewrite the tree for each app, then run check
check APP...                compare the working tree against --ref (default origin/main)
migrate-base INPUT --dir D  move a cluster-config-resourceset input into apps/D/ as a base folder, then check
check-base INPUT --dir D    compare a base folder against --ref

--base INPUT     the app shares a namespace whose base folder is INPUT; only the app's Kustomization depends on it
--absorb INPUT   move that cluster-config-resourceset input's objects into the app folder and point the input at
                 the empty stub, so its Kustomization stays healthy and owns nothing until the legacy teardown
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
CONFIG_RSET = f"{LIVE}/config/cluster-config-resourceset.yaml"
STUB = f"{LIVE}/stubs/empty"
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
    for item in (yaml.safe_load(text)["spec"].get("inputs") or []):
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


def add_apps_input(path, name, deps, folder=None, base=False):
    lines = path.read_text().splitlines(keepends=True)
    anchor = [i for i, line in enumerate(lines) if line.rstrip("\n") == "  resourcesTemplate: |"]
    if len(anchor) != 1:
        raise MigrationError(f"{path}: resourcesTemplate anchor not found")
    if any(line.rstrip("\n") == f"    - name: {name}" for line in lines[: anchor[0]]):
        raise MigrationError(f"{name}: already registered in {path}")
    block = [
        f"    - name: {name}\n",
        f"      path: {LIVE}/apps/{folder or name}\n",
        f"      dependsOn: [{', '.join(deps)}]\n",
    ]
    if base:
        block.append("      base: true\n")
    lines[anchor[0] : anchor[0]] = block
    path.write_text("".join(lines))


def config_rset_input(root, name, ref=None):
    text = git_show(root, ref, CONFIG_RSET) if ref else (root / CONFIG_RSET).read_text()
    for item in (yaml.safe_load(text)["spec"].get("inputs") or []):
        if item["name"] == name:
            return item
    raise MigrationError(f"{name}: no input in {CONFIG_RSET}" + (f" at {ref}" if ref else ""))


def repoint_input(path, name, new_path):
    lines = path.read_text().splitlines(keepends=True)
    starts = [i for i, line in enumerate(lines) if line.rstrip("\n") == f"    - name: {name}"]
    if len(starts) != 1:
        raise MigrationError(f"{name}: expected one input block in {path}, found {len(starts)}")
    i = starts[0] + 1
    while i < len(lines) and lines[i].startswith("      "):
        if lines[i].startswith("      path: "):
            lines[i] = f"      path: {new_path}\n"
            path.write_text("".join(lines))
            return
        i += 1
    raise MigrationError(f"{name}: no path in its input block in {path}")


def read_kustomization(directory, label):
    kust = yaml.safe_load((directory / "kustomization.yaml").read_text())
    extra = set(kust) - ALLOWED_KUST_KEYS
    if extra:
        raise MigrationError(f"{label}: {directory}/kustomization.yaml has {sorted(extra)}; migrate by hand")
    return list(kust.get("resources", []))


def apps_inputs(root):
    return {i["name"]: i for i in (yaml.safe_load((root / APPS_RSET).read_text())["spec"].get("inputs") or [])}


def config_registered(root, app):
    entries = yaml.safe_load((root / CONFIG_KUST).read_text()).get("resources", [])
    return app in entries


def take_files(root, app_dir, absorb, files, resources, app):
    absorbed_dir = root / config_rset_input(root, absorb)["path"]
    kust_path = absorbed_dir / "kustomization.yaml"
    listed = yaml.safe_load(kust_path.read_text()).get("resources", [])
    for name in files:
        if name not in listed:
            raise MigrationError(f"{app}: {name} is not a resource of {absorb} ({absorbed_dir})")
        if name in resources:
            raise MigrationError(f"{app}: taking {name} from {absorb} would overwrite the app's own file")
        run(["git", "mv", str((absorbed_dir / name).relative_to(root)), str((app_dir / name).relative_to(root))], root)
        remove_line(kust_path, rf"\s*- {re.escape(name)}", app)
    return resources + list(files)


def migrate(root, app, base=None, absorb=None, take=None):
    item = legacy_input(root, app)
    if item["namespace"] != app and not base:
        raise MigrationError(f"{app}: shares namespace {item['namespace']}; pass --base with that namespace's base folder")
    if base and base not in apps_inputs(root):
        raise MigrationError(f"{app}: base {base} is not registered in {APPS_RSET}; migrate it with migrate-base first")
    app_dir = root / LIVE / "apps" / app
    if app_dir.exists():
        raise MigrationError(f"{app}: {app_dir} already exists")
    config_dir = root / LIVE / "config" / app
    resources = []
    absorbed_is_config_dir = bool(absorb) and root / config_rset_input(root, absorb)["path"] == config_dir
    if config_dir.exists() and not absorbed_is_config_dir:
        if not config_registered(root, app):
            raise MigrationError(f"{app}: config/{app} exists but is not listed in {CONFIG_KUST}")
        resources = read_kustomization(config_dir, app)
        run(["git", "mv", str(config_dir.relative_to(root)), str(app_dir.relative_to(root))], root)
        remove_line(root / CONFIG_KUST, rf"\s*- {re.escape(app)}", app)
    else:
        app_dir.mkdir(parents=True)

    if absorb and take:
        resources = take_files(root, app_dir, absorb, take, resources, app)
    elif absorb:
        absorbed_dir = root / config_rset_input(root, absorb)["path"]
        absorbed = read_kustomization(absorbed_dir, absorb)
        clash = set(absorbed) & set(resources)
        if clash:
            raise MigrationError(f"{app}: absorbing {absorb} would overwrite {sorted(clash)}")
        for name in absorbed:
            run(["git", "mv", str((absorbed_dir / name).relative_to(root)), str((app_dir / name).relative_to(root))], root)
        run(["git", "rm", "-q", str((absorbed_dir / "kustomization.yaml").relative_to(root))], root)
        resources += absorbed
        repoint_input(root / CONFIG_RSET, absorb, STUB)

    values_path = root / LIVE / "charts" / f"{app}.yaml"
    (app_dir / "helmrepository.yaml").write_text(helmrepository_text(app, item["chart"]))
    (app_dir / "helmrelease.yaml").write_text(helmrelease_text(app, item, values_path.read_text()))
    (app_dir / "kustomization.yaml").write_text(kustomization_text(resources + ["helmrepository.yaml", "helmrelease.yaml"]))

    run(["git", "rm", "-q", str(values_path.relative_to(root))], root)
    remove_line(root / CHARTS_KUST, rf"\s*- {re.escape(app)}\.yaml", app)
    remove_legacy_input(root / LEGACY_RSET, app)
    add_apps_input(root / APPS_RSET, app, (item.get("dependsOn") or []) + ([base] if base else []))
    run(["git", "add", "-A", str((root / LIVE).relative_to(root))], root)


def migrate_base(root, name, folder):
    item = config_rset_input(root, name)
    src = root / item["path"]
    dest = root / LIVE / "apps" / folder
    if dest.exists():
        raise MigrationError(f"{name}: {dest} already exists")
    resources = read_kustomization(src, name)
    run(["git", "mv", str(src.relative_to(root)), str(dest.relative_to(root))], root)
    (dest / "kustomization.yaml").write_text(kustomization_text(resources))
    remove_legacy_input(root / CONFIG_RSET, name)
    add_apps_input(root / APPS_RSET, name, item.get("dependsOn") or [], folder=folder, base=True)
    run(["git", "add", "-A", str((root / LIVE).relative_to(root))], root)


def build_at_ref(root, ref, path, tmp):
    if not git_path_exists(root, ref, path):
        return {}
    directory = export_dir(root, ref, path, tmp)
    return {key(o): strip_prune(o) for o in load_docs(run(["kustomize", "build", str(directory)], root))}


def compare_objects(old, new):
    if old == new:
        return []
    missing = sorted(set(old) - set(new))
    added = sorted(set(new) - set(old))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    return [f"config objects differ: missing={missing} added={added} changed={changed}"]


def check_base(root, name, folder, ref):
    problems = []
    old_item = config_rset_input(root, name, ref)
    with tempfile.TemporaryDirectory() as tmp:
        old = build_at_ref(root, ref, old_item["path"], tmp)
    new = {key(o): strip_prune(o) for o in load_docs(run(["kustomize", "build", f"{LIVE}/apps/{folder}"], root))}
    problems += compare_objects(old, new)
    inputs = apps_inputs(root)
    if name not in inputs:
        problems.append(f"no input in {APPS_RSET}")
    else:
        if inputs[name].get("path") != f"{LIVE}/apps/{folder}":
            problems.append(f"input path {inputs[name].get('path')} != {LIVE}/apps/{folder}")
        if inputs[name].get("base") is not True:
            problems.append("input lacks base: true")
        if (inputs[name].get("dependsOn") or []) != (old_item.get("dependsOn") or []):
            problems.append(f"dependsOn {inputs[name].get('dependsOn')} != previous {old_item.get('dependsOn')}")
    if any(i["name"] == name for i in (yaml.safe_load((root / CONFIG_RSET).read_text())["spec"].get("inputs") or [])):
        problems.append(f"still registered in {CONFIG_RSET}")
    stale = subprocess.run(
        ["git", "grep", "-n", "-F", f"{old_item['path']}/", "--", ".", ":!*.md"],
        cwd=root, capture_output=True, text=True,
    ).stdout.strip()
    if stale:
        problems.append(f"stale references to {old_item['path']}:\n{stale}")
    return problems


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


def check(root, app, ref, base=None, absorb=None, take=None):
    problems = []
    old_item = legacy_input(root, app, ref)

    with tempfile.TemporaryDirectory() as tmp:
        rset = pathlib.Path(tmp) / "legacy.yaml"
        rset.write_text(git_show(root, ref, LEGACY_RSET))
        old_objs = {key(o): strip_prune(o) for o in load_docs(run(["flux-operator", "build", "rset", "-f", str(rset)], root))}
        old_config = build_at_ref(root, ref, f"{LIVE}/config/{app}", tmp)
        if absorb and take:
            absorbed_path = config_rset_input(root, absorb, ref)["path"]
            for name in take:
                old_config.update({key(o): strip_prune(o) for o in load_docs(git_show(root, ref, f"{absorbed_path}/{name}"))})
        elif absorb:
            absorbed_path = config_rset_input(root, absorb, ref)["path"]
            old_config.update(build_at_ref(root, ref, absorbed_path, pathlib.Path(tmp) / "absorbed"))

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

    problems += compare_objects(old_config, new_objs)

    inputs = apps_inputs(root)
    expected_deps = (old_item.get("dependsOn") or []) + ([base] if base else [])
    if app not in inputs:
        problems.append(f"no input in {APPS_RSET}")
    elif (inputs[app].get("dependsOn") or []) != expected_deps:
        problems.append(f"dependsOn {inputs[app].get('dependsOn')} != expected {expected_deps}")
    if absorb and take:
        remaining_path = root / config_rset_input(root, absorb)["path"]
        remaining = {key(o) for o in load_docs(run(["kustomize", "build", str(remaining_path)], root))}
        left_behind = sorted(set(old_config) & remaining)
        if left_behind:
            problems.append(f"{absorb} still renders taken objects {left_behind}")
    elif absorb:
        current = config_rset_input(root, absorb).get("path")
        if current != STUB:
            problems.append(f"{absorb} input still points at {current}, not {STUB}")

    if any(i["name"] == app for i in (yaml.safe_load((root / LEGACY_RSET).read_text())["spec"].get("inputs") or [])):
        problems.append(f"still registered in {LEGACY_RSET}")
    if (root / LIVE / "charts" / f"{app}.yaml").exists():
        problems.append(f"charts/{app}.yaml still exists")
    if f"{app}.yaml" in (yaml.safe_load((root / CHARTS_KUST).read_text())["configMapGenerator"][0].get("files") or []):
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
    parser.add_argument("mode", choices=["migrate", "check", "migrate-base", "check-base"])
    parser.add_argument("apps", nargs="+")
    parser.add_argument("--root", default=".")
    parser.add_argument("--ref", default="origin/main")
    parser.add_argument("--base")
    parser.add_argument("--absorb")
    parser.add_argument("--take", type=lambda s: [f for f in s.split(",") if f])
    parser.add_argument("--dir")
    args = parser.parse_args()
    root = pathlib.Path(args.root).resolve()

    if args.mode in ("migrate-base", "check-base") and (len(args.apps) != 1 or not args.dir):
        parser.error(f"{args.mode} takes one input name and --dir")
    if args.absorb and len(args.apps) != 1:
        parser.error("--absorb takes exactly one app")

    failed = False
    for app in args.apps:
        try:
            if args.mode == "migrate-base":
                migrate_base(root, app, args.dir)
            elif args.mode == "migrate":
                migrate(root, app, args.base, args.absorb, args.take)
            if args.mode in ("migrate-base", "check-base"):
                problems = check_base(root, app, args.dir, args.ref)
                summary = f"base folder apps/{args.dir} objects, dependsOn and registration match {args.ref}"
            else:
                problems = check(root, app, args.ref, args.base, args.absorb, args.take)
                summary = f"HelmRelease, HelmRepository, values and config objects match {args.ref}"
        except MigrationError as err:
            problems = [str(err)]
        if problems:
            failed = True
            print(f"RED {app}")
            for p in problems:
                print(f"  {p}")
        else:
            print(f"GREEN {app}: {summary}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
