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

Files live in `kubernetes/platform/config/monitoring/dashboards/`: `<uid>.spec.yaml` is the source, `<uid>.json` is built from it and never edited by hand. The spec format is in `spec.md`.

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

Publish `<out.html>` with the Artifact tool and give the owner the link. Revise the spec, re-run `mock.sh` and republish the same file until the owner approves. Follow the house style in `spec.md`; the main rule is that colour marks a problem and a healthy value stays grey.

Done when the owner approves one spec.

## Build

Create a worktree on a new branch from `main`, copy the approved spec into it, and spawn `dashboard-builder` with the worktree path and the spec path. It builds, wires and checks, then reports; it never changes the spec's design. Run its steps yourself only if a subagent is unavailable, following `.claude/agents/dashboard-builder.md`.

## Verify

The live render stays in the main session, because it writes to live Grafana:

```
.claude/skills/dashboarding/preview.sh --context live <worktree>/kubernetes/platform/config/monitoring/dashboards/<uid>.json <out.png>
```

Read the PNG and compare it with the mock: same panels, same order, same colours on the same data. A difference that comes from Grafana (font sizes, legend text) is fine. A rendering problem (truncated names, empty or oversized panels) is fixed in the spec and goes back through `mock.sh` and the builder; if the fix needs a new spec key, add it to `build.py` and `kit.html` together.

Done when the render answers the brief's questions the way the mock does.

When the owner wants to click through it, run `preview.sh` with `--keep` and give them `https://grafana.internal.tomnowak.work/d/wip-<uid>`. Delete it when they are done: run `preview.sh` again without `--keep`.

## PR

Push the builder's branch and open a draft PR with `gh pr create --repo ionfury/homelab --base main --draft`. The body is 2-3 sentences plus the mock link; attach or link the render. The owner merges.

After merge, open the dashboard on live and run `.claude/scripts/check-dashboard.sh --context live kubernetes/platform/config/monitoring/dashboards/<uid>.json`.

## Notes

- `preview.sh` writes a copy named `wip-<uid>` to live Grafana and deletes it on exit; the owner approved this in December 2026. It never writes the real uid.
- Flux runs `postBuild` substitution over the monitoring config, so dashboard JSON must not contain `${`. `build.py` refuses it; use `$var` without braces.
- `check-dashboard.sh` is red for a metric Prometheus has not seen in 24 hours, even behind `or vector(0)`. That is how the old platform-home hid four dead panels.
