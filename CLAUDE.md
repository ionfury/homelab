# Homelab

Bare-metal Talos clusters provisioned by Terragrunt (`infrastructure/`) and run by Flux from this repo (`kubernetes/`). `main` is the desired state of `live`. A merged PR builds a stable OCI artifact that `live` pulls directly; canaries check it after deploy. `live` is the only running cluster (ADR 0008); `dev` on node45 returns as a disposable cluster once issue #2131 lands.

## Principles

- Git is the source of truth. Every change converges from a merged PR with no manual follow-up.
- Never guess a value. Verify tags, chart keys, metric names and versions from the registry, the chart source or the live cluster, and cite the source.
- Before changing a setting, read why it is set: `git log -S'<setting>'` and the commit bodies. Read the ADRs in `docs/adr/` that cover the area. Never reverse a recorded decision silently; raise it, and if the owner agrees, write a new ADR that supersedes the old one.
- If intent is unclear, stop and ask.

## Who does what

| Action | Who |
|---|---|
| Read anything: repo, clusters, logs, metrics, kubeconfig, Terraform state | Claude |
| Branch, commit, push branches, open PRs | Claude |
| Mutate the `dev` cluster with an explicit `--context dev` | Claude |
| Dev changes that reach shared systems (UniFi, commits to `main`, shared AWS) until issue #2131 extracts the dev stack | Owner approves |
| Merge PRs | Owner |
| `task tg:apply-*` and any other infrastructure apply | Owner |
| Live mutations | Owner, running a prepared step from `docs/runbooks/` |
| Irreversible steps (deletes, recreates, reboots, drains, wipes) | Owner says "go" first |
| Read SSM secret values | Only when the owner is present and asks |

Infrastructure runs only through `task tg:*`. Always pass `kubectl --context <cluster>`; the default context is `live`.

## Guardrails

The must-never rules are enforced, not written here:

- `.claude/settings.json` `permissions.deny` and `ask` lists.
- `.claude/hooks/cluster-guard.py` blocks cluster mutations outside `--context dev`. When the owner says go, they run `! touch /tmp/claude-mutation-approved` for one retry.
- `.claude/hooks/manifest-guard.py` blocks StorageClass changes, Flux force or replace, LinuxServer images and tuppr `waitForVolumeDetach`.
- `.claude/hooks/kubectl-audit.sh` logs cluster commands to `~/.claude/kubectl-audit.log`.

If a hook blocks you, read its message and change the approach. Do not work around it.

## Verify

| Change | Command | Pass |
|---|---|---|
| `kubernetes/**` | `task k8s:validate`, then `mise exec -- task k8s:flate` | exit 0 |
| `.github/renovate.json5`, `.renovate/**` | `task renovate:validate` | exit 0 |
| `infrastructure/**` | `task tg:fmt`, `task tg:test-<module>`, `task tg:validate-<stack>`, then `task tg:plan-<stack>` for the owner to review | exit 0; plan shows only the intended diff |
| `.claude/hooks/**`, `.claude/scripts/**`, `.claude/poller/**` | `task claude:test-hooks` | exit 0 |

Never ignore a failing check.

## Where things are

- Reference app: `kubernetes/clusters/live/apps/paperless/`.
- Path-scoped gotchas and touchpoint maps: `.claude/rules/`. They load when you read matching files.
- Read-only cluster checks: `.claude/scripts/`. Each takes `--context` and exits 0 green, 1 red.
- Runbooks: `docs/runbooks/`. Decisions: `docs/adr/`. Planned work: GitHub issues.
