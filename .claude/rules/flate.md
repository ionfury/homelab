---
paths:
  - ".taskfiles/kubernetes/scripts/flate.sh"
  - ".github/workflows/flate.yaml"
  - "kubernetes/clusters/*/apps/apps-resourceset.yaml"
  - "kubernetes/clusters/*/config/cluster-config-resourceset.yaml"
---

# flate

`task k8s:flate` renders Flux output offline with flate (home-operations/flate, pinned in `.mise.toml`) for live and dev. `CMD=test` (default) runs `test all`, `CMD=diff` diffs against `BASE` (default `origin/main`), `CMD=build` renders everything. `ARGS` passes extra flags, for example `ARGS='--skip-kinds Secret'` to include CRDs. CI runs the same task and posts the diff as a sticky PR comment (#2195, #2211).

## Gotchas

- Run it as `mise exec -- task k8s:flate`. A Homebrew flate first on PATH is a different version, and the script refuses it.
- `get hr`, `test hr` and `build hr` miss every `apps/` HelmRelease on 0.8.2: the ResourceSet's directory has its own `kustomization.yaml`. Use `test all`, `build all` or `diff`.
- A `${var}` in the `sourceRef` of a live ResourceSet template makes changed-only diff miss edits under the generated Kustomizations: empty diff, exit 0, no warning. Hardcode `OCIRepository` in live templates (#2195).
- Never pass `--source-root flux-system=.`. flate always adds a synthetic `GitRepository flux-system`, the selector cannot name a kind, and it fails as ambiguous. flate resolves the OCIRepository without it.
- Never `--supply` a full `kustomize build`. Its unsubstituted Kustomizations and ResourceSets shadow the real ones. The task supplies only the generated ConfigMaps, and only for diff.
- The task uses a fresh cache per run. A warm cache shared across edited trees gave a different diff than a cold one.
- Secrets and CRDs are skipped by default. `--skip-kinds Secret` brings CRDs back; never render Secrets.
- `[StaleValues]` means a values key the chart does not read; the key is invented or left over from an older chart.
