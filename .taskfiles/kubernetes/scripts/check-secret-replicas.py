#!/usr/bin/env python3
import glob
import os
import re
import sys

from manifests import load_dir, target_namespaces

REPLICATE_FROM = "replicator.v1.mittwald.de/replicate-from"
ALLOWED = "replicator.v1.mittwald.de/replication-allowed"
ALLOWED_NAMESPACES = "replicator.v1.mittwald.de/replication-allowed-namespaces"
CNPG_SECRET_SUFFIXES = ("app", "superuser", "replication", "ca", "server")
TF_SECRET = re.compile(r'resource\s+"kubernetes_secret(?:_v1)?"\s+"[^"]+"\s*\{(.*?)\n\}', re.S)




def terraform_sources(infrastructure_dir):
    sources = {}
    for path in sorted(glob.glob(os.path.join(infrastructure_dir, "**", "*.tf"), recursive=True)):
        with open(path, encoding="utf-8") as handle:
            content = handle.read()
        for block in TF_SECRET.findall(content):
            name = re.search(r'\bname\s*=\s*"([^"]+)"', block)
            namespace = re.search(r'\bnamespace\s*=\s*"([^"]+)"', block)
            if not name or not namespace:
                continue
            allowed = re.search(rf'"{re.escape(ALLOWED)}"\s*[:=]\s*"([^"]+)"', block)
            namespaces = re.search(rf'"{re.escape(ALLOWED_NAMESPACES)}"\s*[:=]\s*("([^"]*)"|[^\s,}}]+)', block)
            sources[f"{namespace.group(1)}/{name.group(1)}"] = {
                "origin": path,
                "allowed": allowed.group(1) if allowed else None,
                "namespaces": namespaces.group(2) if namespaces and namespaces.group(2) is not None else None,
            }
    return sources


def manifest_sources(documents):
    sources = {}
    for document in documents:
        kind = document["kind"]
        metadata = document.get("metadata") or {}
        namespace = metadata.get("namespace")
        spec = document.get("spec") or {}
        if kind == "Secret":
            names, annotations = [metadata.get("name")], metadata.get("annotations") or {}
        elif kind == "ExternalSecret":
            target = spec.get("target") or {}
            template_metadata = (target.get("template") or {}).get("metadata") or {}
            names, annotations = [target.get("name") or metadata.get("name")], template_metadata.get("annotations") or {}
        elif kind == "Cluster" and document.get("apiVersion", "").startswith("postgresql.cnpg.io/"):
            names = [f"{metadata.get('name')}-{suffix}" for suffix in CNPG_SECRET_SUFFIXES]
            annotations = (spec.get("inheritedMetadata") or {}).get("annotations") or {}
        else:
            continue
        for name in names:
            sources[f"{namespace}/{name}"] = {
                "origin": f"{kind} {namespace}/{metadata.get('name')}",
                "allowed": annotations.get(ALLOWED),
                "namespaces": annotations.get(ALLOWED_NAMESPACES, ""),
            }
    return sources


def namespace_allowed(patterns, namespace):
    for pattern in (entry.strip() for entry in patterns.split(",")):
        if not pattern:
            continue
        try:
            if re.fullmatch(pattern, namespace):
                return True
        except re.error:
            if pattern == namespace:
                return True
    return False


def check(label, documents, sources):
    errors = []
    for document in documents:
        metadata = document.get("metadata") or {}
        source_ref = (metadata.get("annotations") or {}).get(REPLICATE_FROM)
        if document["kind"] != "Secret" or not source_ref:
            continue
        replica = f"{metadata.get('namespace')}/{metadata.get('name')}"
        secret_type = document.get("type", "Opaque")
        if secret_type != "Opaque":
            errors.append(
                f"{label}: replica {replica} has type {secret_type}; replicator targets start empty and must be "
                "type Opaque, or Flux dry-run rejects them (#510, #532, #571)"
            )
        source = sources.get(source_ref)
        if source is None:
            errors.append(f"{label}: replica {replica} replicates from {source_ref}, which is not defined anywhere")
            continue
        if source["allowed"] != "true":
            errors.append(
                f"{label}: replica {replica} replicates from {source_ref} ({source['origin']}), which lacks "
                f'{ALLOWED}: "true"'
            )
            continue
        if source["namespaces"] is None:
            continue
        namespace = metadata.get("namespace") or ""
        if not namespace_allowed(source["namespaces"], namespace):
            errors.append(
                f"{label}: replica {replica} replicates from {source_ref} ({source['origin']}), whose "
                f"{ALLOWED_NAMESPACES} is {source['namespaces']!r} and does not include {namespace} "
                "(#256, #274, #547, #588, #1349)"
            )
    return errors


def main():
    if len(sys.argv) != 5:
        print(
            f"usage: {sys.argv[0]} <platform-dir> <platform-manifests-dir> <cluster-manifests-dir> <infrastructure-dir>",
            file=sys.stderr,
        )
        return 2
    namespaces = target_namespaces(sys.argv[1])
    platform_documents = load_dir(sys.argv[2], namespaces["platform"])
    external = terraform_sources(sys.argv[4])
    errors = []
    clusters = sorted(glob.glob(os.path.join(sys.argv[3], "*")))
    for cluster_dir in clusters:
        cluster = os.path.basename(cluster_dir)
        documents = platform_documents + load_dir(cluster_dir, namespaces["cluster"])
        sources = dict(external)
        sources.update(manifest_sources(documents))
        for error in check(cluster, documents, sources):
            if error not in errors:
                errors.append(error)
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"Secret replicas are Opaque and allowed by their sources in {len(clusters)} clusters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
