#!/usr/bin/env bash
set -euo pipefail

cmd=${1:?usage: flate.sh test|diff|build [cluster...]}
shift
[ "$#" -gt 0 ] || set -- live dev

cd "$(git rev-parse --show-toplevel)"

want=$(sed -n 's|^"github:home-operations/flate" = "\(.*\)"$|\1|p' .mise.toml)
have=$(flate --version | awk '{print $NF}')
if [ "$have" != "$want" ]; then
  echo "flate $have on PATH ($(command -v flate)) but .mise.toml pins $want; run: mise exec -- task k8s:flate" >&2
  exit 2
fi

work=$(mktemp -d "${TMPDIR:-/tmp}/flate.XXXXXXXXXX")
trap 'rm -rf "$work"' EXIT
printf '{}' > "$work/config.json"
export DOCKER_CONFIG="$work"
export FLATE_REGISTRY_CONFIG="$work/config.json"
export FLATE_CACHE_DIR="${FLATE_CACHE_DIR:-$work/cache}"
export FLATE_NO_PROGRESS="${FLATE_NO_PROGRESS:-true}"

kube_version=$(sed -n 's/^kubernetes_version=//p' kubernetes/platform/versions.env)
read -ra extra <<< "${ARGS:-}"

status=0
for cluster in "$@"; do
  path="kubernetes/clusters/$cluster"
  if [ ! -f "$path/kustomization.yaml" ]; then
    echo "no cluster at $path" >&2
    exit 2
  fi
  common=(--path "$path" --kube-version "$kube_version")
  case "$cmd" in
    test | build)
      args=("$cmd" all "${common[@]}")
      ;;
    diff)
      supply="$work/$cluster-configmaps.yaml"
      {
        kustomize build "$path"
        echo ---
        kustomize build --load-restrictor LoadRestrictionsNone kubernetes/platform/bootstrap
      } | yq 'select(.kind == "ConfigMap")' > "$supply"
      args=(diff all "${common[@]}" --base "${BASE:-origin/main}" --supply "$supply")
      ;;
    *)
      echo "unknown command: $cmd" >&2
      exit 2
      ;;
  esac
  echo "::group::flate $cmd $cluster" >&2
  flate "${args[@]}" ${extra[@]+"${extra[@]}"} || status=1
  echo "::endgroup::" >&2
done
exit "$status"
