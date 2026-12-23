#!/usr/bin/env python3
import glob
import os
import re
import sys

import yaml

from manifests import load_dir, load_documents, load_file, target_namespaces

BASELINE_CAPABILITIES = {
    "AUDIT_WRITE", "CHOWN", "DAC_OVERRIDE", "FOWNER", "FSETID", "KILL", "MKNOD",
    "NET_BIND_SERVICE", "SETFCAP", "SETGID", "SETPCAP", "SETUID", "SYS_CHROOT",
}
WORKLOADS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "CronJob"}
NETWORK_POLICY_KINDS = {"CiliumNetworkPolicy", "NetworkPolicy"}


def pod_spec(document):
    spec = document.get("spec") or {}
    if document["kind"] == "Pod":
        return spec
    if document["kind"] == "CronJob":
        spec = ((spec.get("jobTemplate") or {}).get("spec")) or {}
    return ((spec.get("template") or {}).get("spec")) or {}


def containers(spec):
    for field in ("initContainers", "containers", "ephemeralContainers"):
        for container in spec.get(field) or []:
            yield container


def baseline_violations(spec):
    found = []
    for field in ("hostNetwork", "hostPID", "hostIPC"):
        if spec.get(field):
            found.append(f"{field}: true")
    for volume in spec.get("volumes") or []:
        if "hostPath" in volume:
            found.append(f"hostPath volume {volume.get('name')}")
    pod_seccomp = ((spec.get("securityContext") or {}).get("seccompProfile") or {}).get("type")
    if pod_seccomp == "Unconfined":
        found.append("pod seccompProfile Unconfined")
    for container in containers(spec):
        name = container.get("name")
        context = container.get("securityContext") or {}
        if context.get("privileged"):
            found.append(f"container {name} privileged")
        added = set((context.get("capabilities") or {}).get("add") or [])
        if added - BASELINE_CAPABILITIES:
            found.append(f"container {name} adds {sorted(added - BASELINE_CAPABILITIES)}")
        if (context.get("seccompProfile") or {}).get("type") == "Unconfined":
            found.append(f"container {name} seccompProfile Unconfined")
        for port in container.get("ports") or []:
            if port.get("hostPort"):
                found.append(f"container {name} hostPort {port['hostPort']}")
    return found


def restricted_violations(spec):
    found = baseline_violations(spec)
    pod_context = spec.get("securityContext") or {}
    pod_non_root = pod_context.get("runAsNonRoot")
    pod_seccomp = (pod_context.get("seccompProfile") or {}).get("type")
    if pod_context.get("runAsUser") == 0:
        found.append("pod runAsUser 0")
    for container in containers(spec):
        name = container.get("name")
        context = container.get("securityContext") or {}
        if context.get("allowPrivilegeEscalation") is not False:
            found.append(f"container {name} missing allowPrivilegeEscalation: false")
        non_root = context.get("runAsNonRoot", pod_non_root)
        if non_root is not True:
            found.append(f"container {name} missing runAsNonRoot: true")
        if context.get("runAsUser") == 0:
            found.append(f"container {name} runAsUser 0")
        seccomp = (context.get("seccompProfile") or {}).get("type", pod_seccomp)
        if seccomp not in ("RuntimeDefault", "Localhost"):
            found.append(f"container {name} missing seccompProfile RuntimeDefault")
        capabilities = context.get("capabilities") or {}
        if "ALL" not in (capabilities.get("drop") or []):
            found.append(f"container {name} does not drop ALL capabilities")
        if set(capabilities.get("add") or []) - {"NET_BIND_SERVICE"}:
            found.append(f"container {name} adds capabilities beyond NET_BIND_SERVICE")
    return list(dict.fromkeys(found))


CHECKS = {"restricted": restricted_violations, "baseline": baseline_violations}


def platform_namespaces(platform_dir):
    resourceset = load_file(os.path.join(platform_dir, "namespaces.yaml"))[0]
    return {entry["name"]: entry for entry in resourceset["spec"]["inputs"]}


def chart_namespaces(platform_dir):
    resourceset = load_file(os.path.join(platform_dir, "helm-charts.yaml"))[0]
    return {entry["name"]: entry["namespace"] for entry in resourceset["spec"]["inputs"]}


def is_helm_test(document):
    hooks = ((document.get("metadata") or {}).get("annotations") or {}).get("helm.sh/hook", "")
    return "test" in [hook.strip() for hook in hooks.split(",")]


def pss_errors(namespaces, sources):
    errors = []
    for label, namespace, documents in sources:
        level = (namespaces.get(namespace) or {}).get("security")
        check = CHECKS.get(level)
        if check is None:
            continue
        for document in documents:
            if document["kind"] not in WORKLOADS or is_helm_test(document):
                continue
            violations = check(pod_spec(document))
            if violations:
                name = (document.get("metadata") or {}).get("name")
                errors.append(
                    f"{label}: {document['kind']} {name} in {level} namespace {namespace} is rejected by "
                    f"PodSecurity admission: {'; '.join(violations)} (#337, #614)"
                )
    return errors


def coverage_errors(namespaces, documents):
    covered = set()
    for document in documents:
        if document["kind"] in NETWORK_POLICY_KINDS:
            covered.add((document.get("metadata") or {}).get("namespace"))
    errors = []
    for name, entry in sorted(namespaces.items()):
        policy = entry.get("networkPolicy")
        if isinstance(policy, dict) and policy.get("profile"):
            continue
        if name not in covered:
            errors.append(
                f"namespace {name} has no network-policy profile in namespaces.yaml and no CiliumNetworkPolicy "
                "under kubernetes/platform/config, so the cluster-wide baselines leave it with DNS and "
                "intra-namespace traffic only"
            )
    return errors


def allows_own_namespace(document, namespace):
    if document["kind"] != "CiliumNetworkPolicy" or document["metadata"].get("namespace") != namespace:
        return False
    spec = document.get("spec") or {}
    return spec.get("endpointSelector") == {} and all(
        any({} in (rule.get(peers) or []) and not rule.get("toPorts") for rule in spec.get(direction) or [])
        for direction, peers in (("ingress", "fromEndpoints"), ("egress", "toEndpoints"))
    )


def app_folders(clusters_dir):
    for path in sorted(glob.glob(os.path.join(clusters_dir, "**", "kustomization.yaml"), recursive=True)):
        folder = os.path.dirname(path)
        resources = [os.path.join(folder, name) for name in load_file(path)[0].get("resources") or []]
        yield folder, list(load_documents([resource for resource in resources if os.path.isfile(resource)]))


def intra_namespace_errors(platform_dir, clusters_dir, manifests):
    template = load_file(os.path.join(platform_dir, "namespaces.yaml"))[0]["spec"]["resourcesTemplate"]
    policies = [
        document
        for document in yaml.safe_load_all(re.sub(r"(?m)^\s*<<-? .*>>$", "", template))
        if document and document.get("kind") == "CiliumNetworkPolicy"
    ]
    sources = [
        ("kubernetes/platform/namespaces.yaml", "<< inputs.name >>", policies),
        ("kubernetes/platform/config", "flux-system", manifests),
    ]
    for folder, documents in app_folders(clusters_dir):
        for document in documents:
            if document["kind"] == "Namespace":
                sources.append((folder, document["metadata"]["name"], documents))
    return len(sources), [
        f"{source}: no CiliumNetworkPolicy lets pods in namespace {namespace} reach each other"
        for source, namespace, documents in sources
        if not any(allows_own_namespace(document, namespace) for document in documents)
    ]


def main():
    if len(sys.argv) != 5:
        print(
            f"usage: {sys.argv[0]} <platform-dir> <platform-manifests-dir> <helm-output-dir> <clusters-dir>",
            file=sys.stderr,
        )
        return 2
    platform_dir, manifests_dir, helm_dir, clusters_dir = sys.argv[1:]
    namespaces = platform_namespaces(platform_dir)
    manifests = load_dir(manifests_dir, target_namespaces(platform_dir)["platform"])

    sources = []
    for chart, namespace in sorted(chart_namespaces(platform_dir).items()):
        path = os.path.join(helm_dir, f"{chart}.yaml")
        if os.path.exists(path):
            sources.append((f"chart {chart}", namespace, [d for d in load_file(path) if d.get("kind")]))
    by_namespace = {}
    for document in manifests:
        by_namespace.setdefault((document.get("metadata") or {}).get("namespace"), []).append(document)
    for namespace, documents in sorted(by_namespace.items(), key=lambda item: str(item[0])):
        sources.append(("platform config", namespace, documents))

    checked, intra_errors = intra_namespace_errors(platform_dir, clusters_dir, manifests)
    errors = pss_errors(namespaces, sources) + coverage_errors(namespaces, manifests) + intra_errors
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"{len(namespaces)} platform namespaces pass PodSecurity and network policy coverage")
    print(f"{checked} namespace sources allow intra-namespace traffic")
    return 0


if __name__ == "__main__":
    sys.exit(main())
