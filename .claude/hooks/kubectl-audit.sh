#!/usr/bin/env bash

INPUT=$(cat)
CMD=$(echo "$INPUT" | jq -r '.tool_input.command // ""')

if echo "$CMD" | grep -qE '\b(kubectl|helm|flux|talosctl|terragrunt|tofu|terraform)\b|\btask[[:space:]]+[^[:space:]]*(tg|talos|k8s|inv|dr):'; then
  echo "[$(date -u '+%Y-%m-%dT%H:%M:%SZ')] $CMD" >> ~/.claude/kubectl-audit.log
fi
