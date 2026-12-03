import glob
import json
import os
import re
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cluster-guard.py")
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
SCRIPT_ALLOW = re.compile(r"Bash\((\./)?\.claude/scripts/([A-Za-z0-9_.-]+\.sh) \*\)")
KUBECTL_CALL = re.compile(r"(?:^|[;&|(]|\$\(|\bthen|\bdo)\s*(?:rtk\s+)?kubectl\s")

RUNNER = """
import importlib.util
import sys
spec = importlib.util.spec_from_file_location("cluster_guard", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
module.APPROVAL_TOKEN = sys.argv[2]
module.main()
"""

ALLOW = [
    "kubectl get pods -A",
    "kubectl --context dev delete pod web-0",
    "kubectl delete pod web-0 --context=dev",
    "rtk kubectl --context dev apply -f app.yaml",
    "kubectl apply --dry-run=client -f app.yaml",
    "kubectl --context dev exec -it web-0 -- sh",
    "kubectl exec -n media web-0 -- cat /etc/hosts",
    "kubectl exec web-0 -- curl -s http://localhost:8080/health",
    "kubectl exec web-0 -- wget -qO- http://localhost:8080/metrics",
    "kubectl exec web-0 -c app -- ls /data",
    "kubectl exec web-0 -- env",
    "kubectl exec web-0 -- printenv HOME",
    "rtk kubectl exec web-0 -- cat /config/app.yaml",
    "for p in a b; do kubectl get pod $p; done",
    "if kubectl get ns media; then echo present; fi",
    "cat <<EOF > notes.txt\nkubectl delete pod web-0\nEOF",
    "tee notes.txt <<'EOF'\nkubectl delete pod web-0\nEOF",
    "git commit -m \"$(cat <<'EOF'\nfix: kubectl delete pod web-0\nEOF\n)\"",
    "bash <<EOF\nkubectl get pods\nEOF",
    "git push -u origin claude/enforcement-fixes",
    "helm template app ./chart",
    "flux get kustomizations",
    "talosctl --nodes 10.0.0.1 get members",
    "task k8s:validate",
    ".claude/scripts/cluster-health.sh --context live",
    ".claude/scripts/cluster-health.sh --context live paperless",
    ".claude/scripts/promql.sh --context live alerts --firing",
    ".claude/scripts/logql.sh --context live tail '{namespace=\"paperless\"}' --since 30m",
    ".claude/scripts/check-deployment-health.sh --context live paperless paperless",
    ".claude/scripts/hubble-debug.sh --context live paperless 15m",
    ".claude/scripts/incident.sh latest",
    ".claude/scripts/incident.sh list",
    ".claude/scripts/longhorn-health.sh --context live",
    ".claude/scripts/open-prs.sh",
    ".claude/scripts/upgrade-state.sh --context live",
    "kubectl --context live -n monitoring exec alertmanager-kube-prometheus-stack-0 -c alertmanager -- wget -qO- http://localhost:9093/api/v2/alerts",
    "kubectl --context live -n monitoring port-forward svc/loki-headless 3100:3100",
    "rtk kubectl --context live logs -n paperless deploy/paperless --previous",
    "flux --context live get helmreleases -A",
    "flux list artifact oci://ghcr.io/ionfury/homelab/platform",
    "gh run list --workflow=build-platform-artifact.yaml --limit=5",
    "gh issue comment 2131 --repo ionfury/homelab --body 'Progress in #2143'",
    "gh issue edit 2131 --repo ionfury/homelab --add-label priority/high --remove-label priority/low",
    "gh issue close 2131 --repo ionfury/homelab --reason completed --comment 'Done in #2143'",
    ".claude/scripts/incident.sh resolve ~/.homelab/incidents/KubePodCrashLooping-2026-12-01.md",
    "ls -t ~/.homelab/handoff/*.md | head -n 1",
    ".claude/scripts/incident.sh resolved | head -n 1",
    ".claude/scripts/incident.sh resolved KubePodCrashLooping",
    "git log -1 --format='%h %ad' -- docs/runbooks/longhorn-rwx-xfs-corruption.md",
    "kubectl --context live -n longhorn-system get volumes.longhorn.io pvc-123 -o jsonpath='{.status.currentNodeID}'",
    "flux --context live -n flux-system get helmreleases",
    "talosctl -n 10.0.0.1 dmesg",
    "gh pr diff 2144 --repo ionfury/homelab",
]

BLOCK = [
    "kubectl delete pod web-0",
    "kubectl --context live delete pod web-0",
    "kubectl -n media scale deploy web --replicas=0",
    "rtk kubectl delete pod web-0",
    "rtk proxy kubectl rollout restart deploy/web",
    "env KUBECONFIG=/tmp/k kubectl delete pod web-0",
    "timeout 30 kubectl delete pod web-0",
    "echo web-0 | xargs -n 1 kubectl delete pod",
    "bash -c \"kubectl delete pod web-0\"",
    "sh -c 'rtk kubectl delete pod web-0'",
    "echo $(kubectl delete pod web-0)",
    "echo `kubectl delete pod web-0`",
    "for p in a b; do kubectl delete pod $p; done",
    "for p in a b; do rtk kubectl delete pod $p; done",
    "if true; then kubectl delete pod web-0; fi",
    "if false; then :; else kubectl delete pod web-0; fi",
    "if false; then :; elif kubectl delete pod web-0; then :; fi",
    "while true; do kubectl delete pod web-0; done",
    "until false; do kubectl delete pod web-0; done",
    "{ kubectl delete pod web-0; }",
    "! kubectl delete pod web-0",
    "if ! kubectl delete pod web-0; then echo failed; fi",
    "bash <<EOF\nkubectl delete pod web-0\nEOF",
    "sh <<'EOF'\nkubectl delete pod web-0\nEOF",
    "zsh -s <<-EOF\n\tkubectl delete pod web-0\n\tEOF",
    "rtk bash <<EOF\necho hi\nkubectl delete pod web-0\nEOF",
    "cat <<EOF | bash\nkubectl delete pod web-0\nEOF",
    "kubectl exec -it web-0 -- sh",
    "kubectl exec web-0 -- rm -rf /data",
    "kubectl exec web-0 -- bash -c 'cat /etc/hosts'",
    "kubectl exec web-0 -- curl -X POST http://localhost:8080/reset",
    "kubectl exec web-0 -- curl -XDELETE http://localhost:8080/x",
    "kubectl exec web-0 -- curl -sXPOST http://localhost:8080/x",
    "kubectl exec web-0 -- curl -d a=b http://localhost:8080/x",
    "kubectl exec web-0 -- curl --data=a http://localhost:8080/x",
    "kubectl exec web-0 -- wget --post-data=a http://localhost:8080/x",
    "kubectl exec web-0 -- env rm -rf /data",
    "kubectl exec web-0 ls",
    "kubectl --context dev delete pod web-0 --force",
    "kubectl delete pod web-0 --grace-period=0",
    "kubectl delete storageclass fast",
    "helm upgrade app ./chart",
    "helm uninstall longhorn -n longhorn-system",
    "flux suspend hr app",
    "talosctl --nodes 10.0.0.1 reboot",
    "terragrunt apply",
    "tofu plan",
    "task tg:apply-live",
    "git push --force origin claude/x",
    "git push origin main",
    "gh pr merge 2133",
    "touch /tmp/claude-mutation-approved",
    "flux --context live suspend helmrelease paperless -n paperless",
    "flux --context live resume helmrelease paperless -n paperless",
    "kubectl --context live patch ocirepository flux-system -n flux-system --type=merge -p '{}'",
    "kubectl --context live label namespace media network-policy.homelab/enforcement=disabled",
    "kubectl --context live rollout restart deploy/paperless -n paperless",
    "kubectl --context live -n media scale deploy sonarr --replicas=0",
    "kubectl --context live -n longhorn-system patch volumeattachments.longhorn.io pvc-123 --type=merge -p '{}'",
    "kubectl --context live debug node/node44 -n kube-system -it --profile=sysadmin --image=alpine:3.24.2 -- sh",
    "flux --context live -n flux-system suspend helmrelease sonarr",
]


def run(command, token):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": os.getcwd()})
    result = subprocess.run(
        [sys.executable, "-c", RUNNER, HOOK, token],
        input=payload, capture_output=True, text=True,
    )
    if result.returncode not in (0, 2):
        raise RuntimeError(f"hook crashed on {command!r}: {result.stderr}")
    return "block" if result.returncode == 2 else "allow"


def main():
    failures = []
    total = 0
    with tempfile.TemporaryDirectory() as tmp:
        token = os.path.join(tmp, "claude-mutation-approved")

        def expect(command, wanted, label=""):
            nonlocal total
            total += 1
            got = run(command, token)
            if got != wanted:
                failures.append(f"expected {wanted}, got {got}{label}: {command!r}")

        for command in ALLOW:
            expect(command, "allow")
        for command in BLOCK:
            expect(command, "block")

        open(token, "w").close()
        expect("kubectl delete pod web-0", "allow", " (approval token present)")
        if os.path.exists(token):
            failures.append("approval token was not consumed after one approved command")
        expect("kubectl delete pod web-0", "block", " (approval token already used)")

        open(token, "w").close()
        expect("kubectl delete pod web-0 --force", "block", " (token never overrides hard rules)")
        if not os.path.exists(token):
            failures.append("approval token was consumed by a hard-blocked command")

    for path in sorted(glob.glob(os.path.join(SCRIPTS, "*.sh"))):
        name = os.path.relpath(path, os.path.dirname(SCRIPTS))
        with open(path, encoding="utf-8") as handle:
            body = handle.read()
        total += 1
        if run(body, os.path.join(tempfile.gettempdir(), "claude-mutation-never")) != "allow":
            failures.append(f"expected allow, got block: shared script {name} contains a cluster mutation")
        for number, line in enumerate(body.splitlines(), 1):
            if KUBECTL_CALL.search(line) and "--context" not in line:
                failures.append(f"shared script {name}:{number} calls kubectl without --context")

    settings = os.path.join(os.path.dirname(SCRIPTS), "settings.json")
    with open(settings, encoding="utf-8") as handle:
        allows = json.load(handle)["permissions"]["allow"]
    allowed = {}
    for rule in allows:
        match = SCRIPT_ALLOW.fullmatch(rule)
        if match:
            allowed.setdefault(match.group(2), set()).add(match.group(1) or "")
        elif ".claude/scripts/" in rule:
            failures.append(f"settings.json allow {rule} must name one script as Bash(.claude/scripts/<name>.sh *)")
    for name, forms in sorted(allowed.items()):
        total += 1
        if not os.path.isfile(os.path.join(SCRIPTS, name)):
            failures.append(f"settings.json allows .claude/scripts/{name}, which the read-only scan does not cover")
        if forms != {"", "./"}:
            failures.append(f"settings.json must allow both .claude/scripts/{name} and ./.claude/scripts/{name}")

    for failure in failures:
        print(f"FAIL {failure}")
    print(f"{total - len([f for f in failures if f.startswith('expected')])}/{total} cases passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
