#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  cat >&2 <<USAGE
Usage: $(basename "$0") <known-good-7char-sha> <higher-X.Y.Z>

Owner-only emergency rollback. Re-tags a known-good platform artifact in GHCR with a
higher stable semver so live rolls back on its next OCIRepository poll. Reverting the
PR on main is preferred when time allows.

Requires GITHUB_TOKEN with packages:write, GITHUB_USER, docker and the flux CLI.
USAGE
  exit 2
fi

SHA="$1"
VERSION="$2"
REGISTRY="ghcr.io"
IMAGE="ghcr.io/${GITHUB_USER}/homelab/platform"

echo "Authenticating to GHCR..."
echo "${GITHUB_TOKEN}" | docker login "${REGISTRY}" -u "${GITHUB_USER}" --password-stdin

echo "Finding artifact for sha=${SHA}..."
flux list artifact "oci://${IMAGE}" | grep "sha-${SHA}" || {
  echo "ERROR: No sha-${SHA} artifact found. Check that the build workflow completed."
  exit 1
}

echo "Tagging ${IMAGE}:sha-${SHA} as ${VERSION} (stable semver)..."
flux tag artifact \
  "oci://${IMAGE}:sha-${SHA}" \
  --tag "${VERSION}"

echo "Tagging ${IMAGE}:sha-${SHA} as validated-${SHA}..."
flux tag artifact \
  "oci://${IMAGE}:sha-${SHA}" \
  --tag "validated-${SHA}"

echo "Done. Live cluster will pick up ${VERSION} on next OCIRepository poll."
echo "Verify: kubectl --context live get ocirepository flux-system -n flux-system -o jsonpath='{.status.artifact.revision}'"
