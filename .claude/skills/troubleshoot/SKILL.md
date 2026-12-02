---
name: troubleshoot
description: Diagnose a live incident read-only and hand back one decision and the next command. With no argument, resumes the latest unresolved incident in ~/.homelab/incidents/.
argument-hint: "[incident file, alert name or symptom]"
disable-model-invocation: true
---

# /troubleshoot

Incident: $ARGUMENTS

## Find the incident file

Incident files live in `~/.homelab/incidents/` as `<alert>-<YYYY-MM-DD>.md`. The alert poller writes them and `/handoff` reads them. `.claude/scripts/incident.sh` is the only code that reads or changes their status.

- No argument: run `.claude/scripts/incident.sh latest`. If it prints a path, read that file and resume from where its log stops. If it exits 1, there is no open incident; ask the owner what is broken.
- An argument that is a path: read that file.
- Any other argument: run `.claude/scripts/incident.sh find '<argument>'`. If nothing matches, run `.claude/scripts/incident.sh new '<argument>'` to create the file.

Done when you have one incident file open and have told the owner its path.

## Diagnose

Invoke the `troubleshooting` skill and follow it from step 1, writing to this incident file. If the file already has a red evidence query, rerun that query first: it tells you whether the incident is still live.

## Close

The incident is resolved only when the evidence query from step 2 of the method is green after the fix reached live, and the owner agrees. Then run `.claude/scripts/incident.sh resolve <file>`, which sets `status: resolved` in the front matter. Leave every other incident `status: open`.
