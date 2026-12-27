import glob
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
POLLER = os.path.join(os.path.dirname(HERE), "scripts", "alert-poller.sh")
FIXTURE = os.path.join(HERE, "fixture-alerts.json")
NOW = "1796119200"

FAKE_CLAUDE = """#!/bin/bash
python3 -c 'import json, sys; print(json.dumps(sys.argv[1:]))' "$@" >> "$FAKE_LOG/claude.log"
echo "SUMMARY: fake cause, run fake command"
echo "rest of the report"
"""

FAKE_CURL = """#!/bin/bash
cat >> "$FAKE_LOG/discord.log"
echo >> "$FAKE_LOG/discord.log"
"""

failures = []


def check(condition, message):
    if not condition:
        failures.append(message)


def lines(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as handle:
        return [line for line in handle.read().splitlines() if line]


def filtered(now):
    result = subprocess.run([POLLER, "filter", "--now", now], stdin=open(FIXTURE), capture_output=True, text=True, check=True)
    return [json.loads(line)["alertname"] for line in result.stdout.splitlines()]


def sandbox(tmp, cap="3"):
    bin_dir = os.path.join(tmp, "bin")
    log_dir = os.path.join(tmp, "log")
    os.makedirs(bin_dir)
    os.makedirs(log_dir)
    for name, body in (("claude", FAKE_CLAUDE), ("curl", FAKE_CURL)):
        path = os.path.join(bin_dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(body)
        os.chmod(path, 0o755)
    env = dict(os.environ)
    env.update({
        "PATH": f"{bin_dir}:{env['PATH']}",
        "FAKE_LOG": log_dir,
        "HOMELAB_INCIDENTS_DIR": os.path.join(tmp, "incidents"),
        "HOMELAB_STATE_DIR": os.path.join(tmp, "state"),
        "DISCORD_WEBHOOK_URL": "https://discord.invalid/api/webhooks/test",
        "POLLER_DAILY_CAP": cap,
        "HOMELAB_MCP_KEY": "test-key",
    })
    return env, log_dir


def poll(env, *extra):
    return subprocess.run([POLLER, "--alerts-file", FIXTURE, "--now", NOW, *extra], env=env, capture_output=True, text=True)


def main():
    check(filtered(NOW) == ["KubePodCrashLooping", "LonghornVolumeFillingUp"],
          f"filter at 30m should keep only KubePodCrashLooping and LonghornVolumeFillingUp, got {filtered(NOW)}")
    later = str(int(NOW) + 3600)
    check("KubeJobFailed" in filtered(later), "KubeJobFailed should qualify once it has fired for 30 minutes")
    for name in ("CertificateExpiring", "NodeDown", "BusinessHoursOnly", "PendingThing", "Watchdog", "InfoInhibitor"):
        check(name not in filtered(later), f"{name} is silenced, inhibited, muted, unprocessed or ignored and must never qualify")

    with tempfile.TemporaryDirectory() as tmp:
        env, log = sandbox(tmp)
        result = poll(env, "--dry-run")
        check(result.returncode == 0, f"dry run failed: {result.stderr}")
        check(result.stdout.count("would diagnose") == 2, f"dry run should plan two diagnoses: {result.stdout}")
        check(not os.path.exists(env["HOMELAB_INCIDENTS_DIR"]) and not os.path.exists(env["HOMELAB_STATE_DIR"]),
              "dry run must not write incidents or state")
        check(not lines(os.path.join(log, "claude.log")) and not lines(os.path.join(log, "discord.log")),
              "dry run must not call claude or Discord")

        result = poll(env)
        check(result.returncode == 0, f"poll failed: {result.stderr}")
        incidents = sorted(glob.glob(os.path.join(env["HOMELAB_INCIDENTS_DIR"], "*.md")))
        check(len(incidents) == 2, f"expected two incident files, got {incidents}")
        for path in incidents:
            with open(path, encoding="utf-8") as handle:
                body = handle.read()
            check("status: open" in body and "SUMMARY: fake cause" in body,
                  f"{path} should be open and hold the diagnosis")
        calls = lines(os.path.join(log, "claude.log"))
        check(len(calls) == 2, f"expected two claude runs, got {len(calls)}")
        for call in calls:
            args = json.loads(call)
            call = " ".join(args)
            for flag in ("--model haiku", "--effort low", "--max-turns", "--permission-mode dontAsk", "--setting-sources project"):
                check(flag in call, f"claude call is missing {flag}")
            check("--strict-mcp-config" in args, "claude must load no other MCP server")
            check(args[args.index("--mcp-config") + 1].endswith(".claude/poller/mcp.json"), "claude must load the gateway config")
            tools = args[args.index("--tools") + 1]
            check(not {"Edit", "Write", "NotebookEdit", "Agent"} & set(tools.split(",")), f"claude must not get write tools: {tools}")
            for rule in ("Edit", "Write", "Bash(kubectl *)", "Bash(kubectl config *)", "Bash(flux reconcile *)", "Bash(gh *)"):
                check(rule in args[args.index("--disallowedTools"):], f"claude call must deny {rule}")
            for rule in args[args.index("--allowedTools") + 1:args.index("--disallowedTools")]:
                check(rule in ("Read", "Grep", "Glob", "Skill(troubleshooting)", "mcp__homelab") or "--context live" in rule or rule.split("(")[1].split(" ")[0] in ("git", "kustomize", "helm"),
                      f"allowed rule {rule} is not read-only or not pinned to --context live")
        posts = [json.loads(line) for line in lines(os.path.join(log, "discord.log"))]
        check(len(posts) == 2 and all("fake cause" in post["content"] for post in posts),
              f"expected two Discord posts carrying the summary, got {posts}")
        check(len(lines(os.path.join(env["HOMELAB_STATE_DIR"], "poller", "runs.log"))) == 2, "expected two runs in state")

        result = poll(env)
        check(result.stdout.count("skip ") == 2, f"open incidents must not re-run: {result.stdout}")
        check(len(lines(os.path.join(log, "claude.log"))) == 2, "a second poll must not call claude again")

        subprocess.run([os.path.join(os.path.dirname(POLLER), "incident.sh"), "resolve", incidents[0]], env=env, check=True, capture_output=True)
        result = poll(env)
        check(result.stdout.count("opened ") == 1 and result.stdout.count("skip ") == 1,
              f"only the resolved incident should be reopened: {result.stdout}")
        with open(incidents[0], encoding="utf-8") as handle:
            check("status: open" in handle.read(), "a resolved incident that fires again the same day is reopened")
        check(len(lines(os.path.join(log, "claude.log"))) == 3, "a resolved incident that fires again gets one new run")
        poll(env)
        check(len(lines(os.path.join(log, "claude.log"))) == 3, "the reopened incident must not run again on the next poll")

    with tempfile.TemporaryDirectory() as tmp:
        env, log = sandbox(tmp, cap="1")
        result = poll(env)
        check(len(lines(os.path.join(log, "claude.log"))) == 1, "daily cap of 1 must allow exactly one claude run")
        bodies = []
        for path in glob.glob(os.path.join(env["HOMELAB_INCIDENTS_DIR"], "*.md")):
            with open(path, encoding="utf-8") as handle:
                bodies.append(handle.read())
        check(any("Daily cap of 1" in body for body in bodies), "the capped incident should say the cap was reached")
        check(len(lines(os.path.join(log, "discord.log"))) == 2, "a capped incident is still posted to Discord")

    with tempfile.TemporaryDirectory() as tmp:
        env, _ = sandbox(tmp)
        env.pop("DISCORD_WEBHOOK_URL")
        env["POLLER_KEYCHAIN_SERVICE"] = "homelab-alert-poller-test-missing"
        env["PATH"] = f"{os.path.join(tmp, 'bin')}:/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin"
        result = poll(env)
        check(result.returncode == 2 and "no Discord webhook" in result.stderr, "a missing webhook must exit 2 before acting")

    with tempfile.TemporaryDirectory() as tmp:
        env, log = sandbox(tmp, cap="1")
        env.pop("HOMELAB_MCP_KEY")
        env["POLLER_KEYCHAIN_SERVICE"] = "homelab-alert-poller-test-missing"
        result = poll(env)
        calls = lines(os.path.join(log, "claude.log"))
        check(result.returncode == 0 and len(calls) == 1 and "--mcp-config" not in json.loads(calls[0]),
              f"a missing gateway key must still diagnose, without MCP: {result.stderr}")

    for failure in failures:
        print(f"FAIL {failure}")
    print("alert poller: " + ("all checks passed" if not failures else f"{len(failures)} check(s) failed"))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
