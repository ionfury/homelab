# Troubleshooting reference

## Reaching the observability stack

- Prometheus and Alertmanager sit behind oauth2-proxy, so `https://<svc>.internal.tomnowak.work` redirects to a login page and cannot serve API calls. `.claude/scripts/promql.sh --context live` opens its own port-forward to `svc/prometheus-operated`. For a single call, `kubectl --context live -n monitoring exec prometheus-kube-prometheus-stack-0 -c prometheus -- wget -qO- 'http://localhost:9090/api/v1/<query|alerts|rules|targets>'` also works; the hook allows `exec` into `wget`.
- Alertmanager: `kubectl --context live -n monitoring exec alertmanager-kube-prometheus-stack-0 -c alertmanager -- wget -qO- 'http://localhost:9093/api/v2/alerts?active=true&silenced=false&inhibited=false'`.
- Loki has no route and its gateway runs 0 replicas. `.claude/scripts/logql.sh --context live` port-forwards `svc/loki-headless` 3100 itself. Useful labels: `namespace`, `pod`, `container`, `node_name`, `stream`. Kubernetes events are under `{job="integrations/kubernetes/eventhandler"}`, so events older than the API server's one hour window are still queryable.
- Hubble: `.claude/scripts/hubble-debug.sh --context live <ns> [since]` port-forwards `svc/hubble-relay`. The flow buffer is short, so an empty Hubble result is weak evidence; the script also reads Cilium `PacketDrop` events, which last longer.
- Browser-only UIs follow `<svc>.internal.tomnowak.work` (Grafana, Hubble, Longhorn, Garage).

## Symptom table

| Symptom | First check | Common cause |
|---|---|---|
| `CrashLoopBackOff` | `kubectl logs --previous`, last exit code in `check-deployment-health.sh` | App error after an image bump, missing config or secret, failed migration |
| `ImagePullBackOff` | `kubectl describe pod` events | Wrong tag or registry, tag without the `v` prefix the registry uses |
| `OOMKilled` | last exit reason, memory limit vs `container_memory_working_set_bytes` | Limit too low, or a leak after an upgrade |
| `Pending` | events, PVC status, node capacity | PVC not bound, insufficient resources, taints |
| Probe failures, `Unhealthy` | probe config vs the app's port and path | Slow start, endpoint changed upstream |
| HelmRelease `values key not found` | the values file in the `configMapGenerator` | File missing from the generator |
| HelmRelease `namespace not found` | `kubernetes/platform/namespaces.yaml` | Namespace not declared |
| HelmRelease `waiting for dependencies` | the `dependsOn` releases | A dependency is not Ready |
| HelmRelease `chart not found` | the HelmRepository URL and chart name | Chart moved registry or was renamed |
| HelmRelease `Stalled`, `RetriesExceeded` | whether the original cause is still present | See [stalled HelmRelease](#stalled-helmrelease) |
| Service unreachable from the gateway | `hubble-debug.sh`, namespace labels | Missing `network-policy.homelab/profile` label |
| App cannot reach its database | `hubble-debug.sh`, `access.network-policy.homelab/postgres` label | Missing access label |
| ExternalSecret not syncing | `.claude/scripts/check-secret-sync.sh --context live <name> <ns>` | Missing SSM parameter or wrong key |
| Certificate or TLS errors | `.claude/scripts/validate-tls.sh --context live [external|internal]` | Issuer not ready, failed CertificateRequest |
| Canary failing | `.claude/scripts/check-canary.sh --context live <app>` | Route, auth or app regression |
| Scrape target missing | `.claude/scripts/check-servicemonitor.sh --context live <job>` | ServiceMonitor disabled in values, port name mismatch |

## Failure chains

```
Storage:  StorageClass missing -> PVC Pending -> Pod Pending -> Helm timeout
Network:  DNS failure -> Service unreachable -> health check fails -> Pod restarted
NetPol:   missing profile label -> no ingress -> Service unreachable from the gateway
          missing access label -> cannot reach the database -> CrashLoopBackOff
Secret:   ExternalSecret fails -> Secret missing -> Pod CrashLoopBackOff
```

Fix the first link, not the last.

## Stalled HelmRelease

A HelmRelease can stay `Stalled` with `RetriesExceeded` after its cause is gone, for example once an ExternalSecret has created the missing Secret, a CRD has landed or a transient pull error has cleared. First prove the cause is gone. Then prepare this for the owner, because it mutates live:

```
flux --context live suspend helmrelease <name> -n flux-system
flux --context live resume helmrelease <name> -n flux-system
```

It recreates nothing and only resets the failure counter. To prevent a repeat, fix the `dependsOn` ordering in a PR.

## Network policy escape hatch

Labelling a namespace `network-policy.homelab/enforcement=disabled` removes its policy and fires an alert after 5 minutes. It is an owner step from `docs/runbooks/network-policy-escape-hatch.md`. The real fix is the missing label or policy, in a PR.

## Pipeline trace

The build runs only when a push to `main` changes `kubernetes/**`. Walk the stages in order and stop at the first red one.

| Stage | Check | Command |
|---|---|---|
| Build | Did the workflow run for the merge? | `gh run list --workflow=build-platform-artifact.yaml --limit=5`, then `gh run view <id> --log-failed` |
| Registry | Is there a new stable tag? | `flux list artifact oci://ghcr.io/ionfury/homelab/platform`, `gh release list --limit=5` |
| Source | Has live fetched it? | `kubectl --context live -n flux-system get ocirepository flux-system -o jsonpath='{.status.artifact.revision}'` |
| Apply | Did the Kustomizations apply it? | `flux --context live get kustomizations -A` |
| Release | Are the HelmReleases Ready? | `flux --context live get helmreleases -A` |
| Health | Are the canaries passing? | `kubectl --context live get canaries -A` |

Failure modes:

| Symptom | Cause |
|---|---|
| Merge done, no build | No `kubernetes/**` file in the change |
| Push to GHCR failed | `GITHUB_TOKEN` lacks `packages: write` |
| Artifact built, no GitHub Release | Release step lacks `contents: write` |
| Artifact in GHCR, live still on the old revision | The tag is not strictly higher than the current one, or the semver constraint is wrong. Live uses `>= 0.0.0`, set in `infrastructure/modules/config/main.tf`. |
| Kustomization failed | A real config error in the merged PR; `task k8s:validate` on that commit usually reproduces it |
| Canary alert after deploy | Broken config reached live; consider a revert |

`docs/architecture/promotion-pipeline.md` has the full design.

## Rollback order

1. Revert the PR on `main`. Claude prepares the revert PR; the owner merges it. A new, higher artifact builds and live picks it up.
2. Emergency only: re-tag a known-good artifact with a higher semver using `scripts/manual-promote.sh <sha> <X.Y.Z>`. It pushes tags to GHCR, a shared system, so the owner runs it.
3. Last resort: pin the live OCIRepository to a previous tag with `kubectl --context live -n flux-system patch ocirepository flux-system --type=merge -p '{"spec":{"ref":{"tag":"<tag>"}}}'`. This is a live mutation the owner runs, and the pin must be removed afterwards or live stops following `main`.
