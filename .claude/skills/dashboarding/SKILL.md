---
name: dashboarding
description: Method for designing and building a Grafana dashboard in the homelab, from a brief to a reviewed HTML mock on live data to dashboard JSON rendered on live Grafana. One spec file drives both the mock and the JSON. Use when creating, redesigning or fixing a dashboard under kubernetes/platform/config/monitoring/.
---

# Dashboarding

A dashboard is a spec file. `mock.sh` renders the spec as an HTML mock filled with live Prometheus data, for the owner to review. `build.py` turns the same spec into Grafana JSON, so the approved mock and the merged dashboard cannot drift. Design needs judgement and the owner; build is mechanical.

| Phase | Who | Output |
|---|---|---|
| Design | Main session (Opus), with the owner | An approved spec and its mock artifact |
| Build | `dashboard-builder` subagent (Sonnet) | A branch with the JSON, the kustomization entry, green checks |
| Verify | Main session | A live render compared with the mock, and the PR |

Files live in `<path>/dashboards/`, where `path` is `kubernetes/platform/config/monitoring` unless the spec names an app folder: `<uid>.spec.yaml` is the source, `<uid>.json` is built from it and never edited by hand. The spec format is in `spec.md`.

## Design

### 1. Brief

Write the audience and the three to five questions the dashboard answers, in order of importance, as the spec's `brief`. For a redesign, render the current dashboard first (`preview.sh` on its JSON) and run `.claude/scripts/check-dashboard.sh --context live <json>` on it; broken panels are part of the brief.

Done when the owner agrees the questions.

### 2. Find the signals

For each question, find the metric that answers it and query it live with `.claude/scripts/promql.sh --context live`. Use a metric only after a query returns it. Read the alert rules that already cover the area (`kubernetes/platform/config/monitoring/*-alerts.yaml`): an alert's `for:` is the debounced version of a raw signal, and a dashboard should agree with the alerts.

Done when every question has a query that returns data today.

### 3. Spec and mock

Write the spec. For a choice between layouts, write two or three specs with an `option` name each. Then:

```
.claude/skills/dashboarding/mock.sh --context live <out.html> <spec.yaml> [<spec.yaml>...]
```

Publish `<out.html>` with the Artifact tool and give the owner the link. Revise the spec, re-run `mock.sh` and republish the same file until the owner approves. Follow the house style in `spec.md`; the main rule is that the dashboard judges health: green is healthy, orange and red are problems, and grey is only for values with nothing to judge.

Done when the owner approves one spec.

## Build

Keep the approved spec at a scratch path outside the repo. Spawn `dashboard-builder` with `isolation: "worktree"` and give it the spec's absolute path, the branch `dashboard/<uid>`, the base branch (`main`), and a commit message whose body says what the dashboard answers and what it replaces. It starts the branch, builds, wires, checks, commits and pushes, then reports; it never changes the design. Its own worktree means this works from a worktree-isolated session too. Run its steps yourself only if a subagent is unavailable, following `.claude/agents/dashboard-builder.md`.

Done when the builder reports green and pushed. A spec problem it reports goes back to Design.

## Verify

The live render stays in the main session, because it writes to live Grafana. Read the built JSON from the pushed branch (`git fetch origin dashboard/<uid>`, then `git show origin/dashboard/<uid>:<path>/dashboards/<uid>.json > <scratch>/<uid>.json`) and render it:

```
.claude/skills/dashboarding/preview.sh --context live --keep <scratch>/<uid>.json <scratch>/<uid>.png
```

Read the PNG and compare it with the mock: same panels, same order, same colours on the same data. A difference that comes from Grafana (font sizes, legend text) is fine. A rendering problem (truncated names, empty or oversized panels) is fixed in the spec and goes back through `mock.sh` and the builder; if the fix needs a new spec key, add it to `build.py` and `kit.html` together.

`--keep` leaves the copy at `https://grafana.internal.tomnowak.work/d/wip-<uid>` so the owner can click through it before merging.

Done when the render answers the brief's questions the way the mock does.

## PR

Open a draft PR from the builder's branch with `gh pr create --repo ionfury/homelab --base main --head dashboard/<uid> --draft`. The body is 2-3 sentences plus the mock link and the `wip-<uid>` link. The owner merges.

## After merge

Once Flux has reconciled the Kustomization that owns `<path>` at the merge commit:

- `.claude/scripts/check-dashboard.sh --context live <path>/dashboards/<uid>.json` exits 0.
- `.claude/skills/dashboarding/preview.sh --context live --delete <scratch>/<uid>.json` removes the WIP copy and prints `deleted wip-<uid>`.

Done when both pass. A WIP copy that outlives its PR is clutter on live Grafana.

## Notes

- `preview.sh` writes only `wip-<uid>` to live Grafana, never the real uid; the owner approved this in December 2026. Without `--keep` it deletes the copy on exit; Grafana has no persistence, so a restart also removes it.
- Flux runs `postBuild` substitution over the monitoring config, so dashboard JSON must not contain `${`. `build.py` refuses it; use `$var` without braces.
- `check-dashboard.sh` is red for a metric Prometheus has not seen in 24 hours, even behind `or vector(0)`. That is how the old platform-home hid four dead panels.
