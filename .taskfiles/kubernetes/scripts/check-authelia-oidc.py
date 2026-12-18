#!/usr/bin/env python3
import glob
import os
import sys

from manifests import load_dir, load_file

GENERATE_KEY = "secret-generator.v1.mittwald.de/autogenerate"
SUFFIX = "-oidc-client-secret"




def generated_client_secrets(cluster_manifests):
    secrets = {}
    for document in load_dir(cluster_manifests):
        metadata = document.get("metadata") or {}
        name = metadata.get("name", "")
        if document["kind"] != "Secret" or metadata.get("namespace") != "authelia" or not name.endswith(SUFFIX):
            continue
        keys = (metadata.get("annotations") or {}).get(GENERATE_KEY, "")
        secrets[name] = {key.strip() for key in keys.split(",") if key.strip()}
    return secrets


def authelia_values(cluster_dir):
    source = "apps/authelia/helmrelease.yaml"
    release = os.path.join(cluster_dir, source)
    if not os.path.exists(release):
        return None, source
    document = (load_file(release) or [{}])[0]
    return ((document.get("spec") or {}).get("values") or {}), source


def check_cluster(cluster, cluster_manifests, cluster_dir):
    errors = []
    secrets = generated_client_secrets(cluster_manifests)
    values, source = authelia_values(cluster_dir)
    if values is None:
        if secrets:
            errors.append(f"{cluster}: {len(secrets)} OIDC client secrets exist but {source} does not")
        return errors

    mounted = set(((values.get("secret") or {}).get("additionalSecrets") or {}).keys())
    oidc = ((values.get("configMap") or {}).get("identity_providers") or {}).get("oidc") or {}
    clients = oidc.get("clients") or []

    referenced = set()
    seen_ids = set()
    for client in clients:
        client_id = client.get("client_id", "<missing client_id>")
        if client_id in seen_ids:
            errors.append(f"{cluster}: client {client_id} is defined twice")
        seen_ids.add(client_id)
        if client.get("consent_mode") != "implicit":
            errors.append(
                f"{cluster}: client {client_id} has consent_mode {client.get('consent_mode')!r}; "
                "set consent_mode: implicit (#1388)"
            )
        if client.get("public"):
            continue
        path = (client.get("client_secret") or {}).get("path", "")
        parts = path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "secrets":
            errors.append(f"{cluster}: client {client_id} client_secret.path {path!r} is not /secrets/<secret>/<key>")
            continue
        secret, key = parts[1], parts[2]
        referenced.add(secret)
        if secret not in mounted:
            errors.append(
                f"{cluster}: client {client_id} reads {path} but {secret} is not listed in "
                "secret.additionalSecrets, so the file is never mounted (#1651)"
            )
        if secret not in secrets:
            errors.append(f"{cluster}: client {client_id} reads {path} but no Secret authelia/{secret} is rendered")
        elif secrets[secret] and key not in secrets[secret]:
            errors.append(
                f"{cluster}: client {client_id} reads key {key} but authelia/{secret} generates {sorted(secrets[secret])}"
            )

    for secret in sorted(secrets):
        if secret not in mounted:
            errors.append(
                f"{cluster}: Secret authelia/{secret} is not listed in secret.additionalSecrets in {source} (#1651)"
            )
        if secret not in referenced:
            errors.append(f"{cluster}: Secret authelia/{secret} has no OIDC client whose client_secret.path reads it")
    for secret in sorted(mounted):
        if secret.endswith(SUFFIX) and secret not in secrets:
            errors.append(f"{cluster}: additionalSecrets lists {secret} but no Secret authelia/{secret} is rendered")
    return errors


def main():
    if len(sys.argv) != 3:
        print(f"usage: {sys.argv[0]} <cluster-manifests-dir> <clusters-dir>", file=sys.stderr)
        return 2
    manifests_root, clusters_root = sys.argv[1], sys.argv[2]
    errors = []
    checked = 0
    for cluster_manifests in sorted(glob.glob(os.path.join(manifests_root, "*"))):
        cluster = os.path.basename(cluster_manifests)
        errors.extend(check_cluster(cluster, cluster_manifests, os.path.join(clusters_root, cluster)))
        checked += 1
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"Authelia OIDC clients registered consistently in {checked} clusters")
    return 0


if __name__ == "__main__":
    sys.exit(main())
