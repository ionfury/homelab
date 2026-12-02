import glob
import os

import yaml


class Loader(yaml.SafeLoader):
    pass


Loader.add_constructor("tag:yaml.org,2002:value", lambda loader, node: loader.construct_scalar(node))


def load_file(path):
    with open(path, encoding="utf-8") as handle:
        return [document for document in yaml.load_all(handle, Loader=Loader) if isinstance(document, dict)]


def load_documents(paths):
    for path in paths:
        for document in load_file(path):
            if document.get("kind"):
                yield document


def identity(document):
    metadata = document.get("metadata") or {}
    group = document.get("apiVersion", "").split("/")[0]
    return (group, document.get("kind"), metadata.get("namespace"), metadata.get("name"))


def target_namespaces(platform_dir):
    prefixes = {"kubernetes/platform/config/": "platform", "${cluster_path}/": "cluster"}
    namespaces = {"platform": {}, "cluster": {}}
    resourceset = load_file(os.path.join(platform_dir, "config.yaml"))[0]
    for entry in resourceset.get("spec", {}).get("inputs", []):
        for prefix, scope in prefixes.items():
            if entry.get("namespace") and entry.get("path", "").startswith(prefix):
                key = entry["path"][len(prefix):].strip("/").replace("/", "-")
                namespaces[scope][key] = entry["namespace"]
    return namespaces


def default_namespace(name, namespaces):
    matches = [key for key in namespaces if name == key or name.startswith(key + "-")]
    return namespaces[max(matches, key=len)] if matches else None


def load_dir(directory, namespaces=None):
    documents = {}
    for path in sorted(glob.glob(os.path.join(directory, "*.yaml"))):
        fallback = default_namespace(os.path.basename(path)[: -len(".yaml")], namespaces or {})
        for document in load_documents([path]):
            metadata = document.setdefault("metadata", {})
            if fallback and not metadata.get("namespace"):
                metadata["namespace"] = fallback
            documents.setdefault(identity(document), document)
    return list(documents.values())
