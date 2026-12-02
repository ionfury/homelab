#!/usr/bin/env bash
set -euo pipefail

for cluster_dir in "$CLUSTERS_DIR"/*/; do
  cluster=$(basename "$cluster_dir")
  for path in "${cluster_dir}"config "${cluster_dir}"config/*/ "${cluster_dir}"apps "${cluster_dir}"apps/*/; do
    path=${path%/}
    [ -f "$path/kustomization.yaml" ] || continue
    name=$(echo "${path#"$cluster_dir"}" | sed 's|/|-|g')
    mkdir -p "$CLUSTER_MANIFESTS_DIR/$cluster"
    echo "Building kustomization: $path"
    kustomize build "$path" > "$CLUSTER_MANIFESTS_DIR/$cluster/${name}.yaml"
  done
done
