---
name: dashboard
description: Design and build a Grafana dashboard with the owner, from a brief to an approved mock on live data to a draft PR with a clickable preview on live Grafana. Done means the merged dashboard passes its query check and the preview copy is gone.
argument-hint: "#<issue> | <uid> | new <what it should show>"
disable-model-invocation: true
model: opus
---

# /dashboard

Target: $ARGUMENTS

The owner is needed three times: to agree the brief, to approve the mock, and to merge. Everything between those is yours. Keep each hand-off to one short message with one link and one question.

## Resolve the target

- No argument: ask the owner which dashboard to redesign, or what a new one should show, and stop.
- `#<issue>`: read it with `gh issue view <n> --repo ionfury/homelab --comments`, and its parent's body for the folder and tier conventions. The issue body is the draft brief: its questions, the dashboards it replaces, the alert files to link and the reference dashboards to link to. Then resolve the uid as below. Comment on the issue at each checkpoint (brief agreed, mock approved with its link, PR opened), and write `Closes #<n>` in the PR body.
- A uid or name: find it with `grep -rln '"uid": "<uid>"' kubernetes/platform/config/monitoring/` and `ls kubernetes/platform/config/monitoring/dashboards/`. If it has a spec, this is a change to that spec. If it is an old hand-written ConfigMap, this is a redesign that moves it to a spec.
- `new <idea>`: pick a short uid, check nothing uses it, and choose the folder from the existing `grafana_folder` annotations.

Done when you know the uid, whether a spec already exists, and the folder.

## Brief (owner checkpoint 1)

Follow the `dashboarding` skill's Design step 1. For a redesign, render the current dashboard with `preview.sh` (without `--keep`) and run `check-dashboard.sh` on it, and lead the brief with what is broken. Send the owner the 3-5 questions and the broken-panel list, and ask: "Are these the right questions?"

For a change to an existing spec that does not change what the dashboard is for, skip this checkpoint and say so. When the target is an issue, check its draft brief against live data and the broken-panel list, and send only what changed; if nothing did, ask the owner to confirm the issue's questions as written.

## Mock (owner checkpoint 2)

Follow Design steps 2 and 3. Publish the mock as an artifact and send the link with one question: which option, or what to change. Iterate on the same artifact. Comments the owner leaves on the artifact count as replies.

Done when the owner says the mock is approved.

## Build, verify and PR

Follow the `dashboarding` skill's Build, Verify and PR steps. Send the owner the PR link and `https://grafana.internal.tomnowak.work/d/wip-<uid>` to click through (owner checkpoint 3: merge).

## After merge

When the owner says it is merged, or a later `/dashboard <uid>` finds the PR merged (`gh pr view <n> --repo ionfury/homelab --json state`), run the `dashboarding` skill's After merge step and report.

## Report

1. **Outcome.** The stage reached: brief sent, mock approved, PR open, or merged and verified.
2. **Links.** Mock artifact, PR, WIP preview (while it exists).
3. **Evidence.** The builder's checks and your render comparison, or the after-merge check.
4. **Next.** The one thing the owner does next.
