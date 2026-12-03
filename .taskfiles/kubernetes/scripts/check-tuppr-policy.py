#!/usr/bin/env python3
import re
import sys

import yaml

from manifests import load_dir

REQUIRED_GATES = {
    ("longhorn.io", "Volume"): "Longhorn volume robustness (#1610, #1647)",
    ("longhorn.io", "ShareManager"): "Longhorn RWX share-managers (#1862, #1997)",
}
MINIMUM_DRAIN_SECONDS = 5 * 60
DURATION = re.compile(r"(\d+(?:\.\d+)?)(h|m|s)")
UNITS = {"h": 3600, "m": 60, "s": 1}


def seconds(value):
    text = str(value or "")
    parts = DURATION.findall(text)
    if not parts or "".join(number + unit for number, unit in parts) != text:
        return None
    return sum(float(number) * UNITS[unit] for number, unit in parts)


def check(document):
    errors = []
    kind = document["kind"]
    name = f"{kind} {(document.get('metadata') or {}).get('name')}"
    spec = document.get("spec") or {}
    if "waitForVolumeDetach" in yaml.safe_dump(spec):
        errors.append(
            f"{name} sets waitForVolumeDetach, which swaps in tuppr's non-retrying drain and passes --drain=false "
            "to talosctl; Talos owns the drain (#1448 set it, #1647 removed it)"
        )
    gates = {
        ((check.get("apiVersion") or "").split("/")[0], check.get("kind"))
        for check in spec.get("healthChecks") or []
    }
    for gate, reason in REQUIRED_GATES.items():
        if gate not in gates:
            errors.append(f"{name} has no {gate[0]} {gate[1]} health check gating each node: {reason}")
    if kind == "TalosUpgrade":
        drain = (spec.get("policy") or {}).get("drainTimeout")
        drain_seconds = seconds(drain)
        if drain_seconds is None or drain_seconds <= MINIMUM_DRAIN_SECONDS:
            errors.append(
                f"{name} spec.policy.drainTimeout is {drain!r}; set it above talosctl's 5m default so Longhorn "
                "replica eviction can finish before the drain gives up (#1856)"
            )
    return errors


def main():
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <platform-manifests-dir>", file=sys.stderr)
        return 2
    documents = [
        document
        for document in load_dir(sys.argv[1])
        if document["kind"] in ("TalosUpgrade", "KubernetesUpgrade")
        and document.get("apiVersion", "").startswith("tuppr.home-operations.com/")
    ]
    found = {document["kind"] for document in documents}
    errors = [f"no {kind} resource rendered" for kind in ("TalosUpgrade", "KubernetesUpgrade") if kind not in found]
    for document in documents:
        errors.extend(check(document))
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if errors:
        return 1
    print(f"tuppr policy guard passed for {len(documents)} upgrade resources")
    return 0


if __name__ == "__main__":
    sys.exit(main())
