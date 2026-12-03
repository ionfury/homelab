#!/usr/bin/env python3
import fnmatch
import json
import os
import re
import shlex
import sys

APPROVAL_TOKEN = "/tmp/claude-mutation-approved"
OWNED_CONTEXTS = {"dev"}
GUARDED_TOOLS = {
    "kubectl", "helm", "flux", "talosctl", "terragrunt", "tofu", "terraform",
    "task", "git", "gh", "xfs_repair",
}
SEPARATORS = {";", ";;", "&", "&&", "|", "||", "|&", "(", ")", "\n"}
REDIRECTS = {">", ">>", "<", "<<", "<<<", ">&", "&>", "&>>", ">|", "<>", "<&"}
WRAPPERS_WITH_VALUE_FLAGS = {
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "stdbuf": {"-i", "-o", "-e"},
    "xargs": {"-I", "-i", "-n", "-L", "-P", "-d", "-E", "-s", "-a"},
    "watch": {"-n", "--interval", "-d"},
    "sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-U"},
    "env": {"-u", "--unset", "-C", "--chdir", "-S"},
    "nohup": set(),
    "time": set(),
    "command": set(),
    "builtin": set(),
    "noglob": set(),
    "exec": set(),
}
WRAPPERS_WITH_POSITIONAL = {"timeout": 1}
SHELL_KEYWORDS = {"do", "then", "else", "elif", "if", "while", "until", "{", "!"}
SHELLS = {"sh", "bash", "zsh"}

KUBECTL_VALUE_FLAGS = {
    "--context", "-n", "--namespace", "--kubeconfig", "--cluster", "--user",
    "-s", "--server", "--as", "--as-group", "--request-timeout", "--token",
}
KUBECTL_MUTATING = {
    "apply", "create", "delete", "patch", "edit", "replace", "scale",
    "autoscale", "drain", "cordon", "uncordon", "taint", "label", "annotate",
    "set", "expose", "run", "debug", "cp",
}
KUBECTL_ROLLOUT_MUTATING = {"restart", "undo", "pause", "resume"}
EXEC_READ_ONLY = {"wget", "curl", "cat", "ls", "env", "printenv"}
CURL_WRITE_FLAGS = {
    "-X", "--request", "-d", "--data", "--data-raw", "--data-binary", "--data-urlencode",
    "--data-ascii", "-F", "--form", "--form-string", "-T", "--upload-file", "--json",
}
WGET_WRITE_FLAGS = {"--post-data", "--post-file", "--method", "--body-data", "--body-file"}
STORAGECLASS_NAMES = {
    "sc", "storageclass", "storageclasses", "storageclass.storage.k8s.io",
    "storageclasses.storage.k8s.io",
}

HELM_VALUE_FLAGS = {"--kube-context", "-n", "--namespace", "--kubeconfig"}
HELM_MUTATING = {
    "install", "upgrade", "uninstall", "delete", "del", "un", "rollback", "test",
}

FLUX_VALUE_FLAGS = {"--context", "-n", "--namespace", "--kubeconfig"}
FLUX_MUTATING = {
    "suspend", "resume", "delete", "create", "install", "uninstall",
    "bootstrap", "push", "tag",
}

TALOS_VALUE_FLAGS = {
    "-n", "--nodes", "-e", "--endpoints", "--talosconfig", "--context",
    "--cluster",
}
TALOS_READ_ONLY = {
    "get", "dmesg", "logs", "health", "version", "dashboard", "read", "list",
    "ls", "containers", "c", "stats", "processes", "ps", "memory", "mounts",
    "netstat", "pcap", "events", "inspect", "time", "disks", "usage", "du",
    "validate", "gen", "config", "support", "completion", "docs", "cgroups",
    "help", "kubeconfig", "cluster",
}

OWNER_ONLY_TASKS = [
    "tg:apply-*", "tg:destroy-*", "talos:wipe-volumes-*", "dr:exercise",
    "inv:power-on-*", "inv:power-off-*", "inv:power-cycle-*", "inv:bootdev_*",
    "inv:sol-activate-*",
]

FILE_MUTATORS = {"rm", "mv", "tee", "truncate", "unlink", "shred"}
INPLACE_EDITORS = {"sed", "perl", "yq", "gsed"}


class Verdict:
    def __init__(self):
        self.hard = []
        self.gated = []
        self.storageclass_paths = []


def unquote(token):
    if len(token) >= 2 and token[0] == token[-1] and token[0] in "'\"":
        return token[1:-1]
    return token


def heredoc_command_words(text):
    words = [unquote(w) for w in text.split()]
    return strip_prefixes(words, {})

def heredoc_feeds_shell(head, tail):
    words = heredoc_command_words(re.split(r"[;&|()`]", head)[-1])
    if words and os.path.basename(words[0]) in SHELLS:
        return True
    for chunk in re.split(r"[;&|]", tail)[1:]:
        words = heredoc_command_words(chunk)
        if words and os.path.basename(words[0]) in SHELLS:
            return True
    return False

def split_heredocs(command):
    lines = command.split("\n")
    kept = []
    bodies = []
    pending = []
    for line in lines:
        if pending:
            delimiter, body = pending[0]
            if line.strip() == delimiter:
                pending.pop(0)
            elif body is not None:
                body.append(line)
            continue
        kept.append(line)
        for m in re.finditer(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1", line):
            body = None
            if heredoc_feeds_shell(line[:m.start()], line[m.end():]):
                body = []
                bodies.append(body)
            pending.append((m.group(2), body))
    return "\n".join(kept), ["\n".join(body) for body in bodies]

def tokenize(command):
    lexer = shlex.shlex(command, posix=False, punctuation_chars=";&|()<>")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    tokens = []
    for token in lexer:
        tokens.append(token)
    return tokens


def split_segments(tokens):
    segments = []
    current = []
    for token in tokens:
        if token in SEPARATORS or (set(token) <= set(";&|()\n") and token):
            if current:
                segments.append(current)
            current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def nested_commands(token):
    if token.startswith("'"):
        return []
    return re.findall(r"\$\(([^()]*)\)", token)


def strip_redirects(raw, redirect_targets):
    words = []
    skip_next = False
    for token in raw:
        if skip_next:
            redirect_targets.append(unquote(token))
            skip_next = False
            continue
        if token in REDIRECTS or re.fullmatch(r"\d*[<>]+&?", token):
            skip_next = True
            continue
        if token == "$":
            continue
        words.append(unquote(token))
    return words


def strip_prefixes(words, env):
    changed = True
    while changed and words:
        changed = False
        head = words[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", head):
            key, _, value = head.partition("=")
            env[key] = value
            words = words[1:]
            changed = True
            continue
        if head in SHELL_KEYWORDS:
            words = words[1:]
            changed = True
            continue
        name = os.path.basename(head)
        if name == "rtk":
            words = words[1:]
            if words and words[0] == "proxy":
                words = words[1:]
            changed = True
            continue
        if name in WRAPPERS_WITH_VALUE_FLAGS:
            value_flags = WRAPPERS_WITH_VALUE_FLAGS[name]
            words = words[1:]
            while words and words[0].startswith("-"):
                flag = words[0]
                words = words[1:]
                if flag in value_flags and words:
                    words = words[1:]
            while name == "env" and words and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", words[0]):
                key, _, value = words[0].partition("=")
                env[key] = value
                words = words[1:]
            for _ in range(WRAPPERS_WITH_POSITIONAL.get(name, 0)):
                if words:
                    words = words[1:]
            changed = True
    return words


def flag_value(args, names):
    for index, arg in enumerate(args):
        for name in names:
            if arg == name and index + 1 < len(args):
                return args[index + 1]
            if arg.startswith(name + "="):
                return arg.split("=", 1)[1]
    return None


def positionals(args, value_flags):
    result = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg == "--":
            break
        if arg.startswith("-"):
            if arg in value_flags:
                skip = True
            continue
        result.append(arg)
    return result


def has_flag(args, *names):
    for arg in args:
        for name in names:
            if arg == name or arg.startswith(name + "="):
                return True
    return False


def is_dry_run(args):
    for arg in args:
        if arg == "--dry-run" or (arg.startswith("--dry-run=") and arg != "--dry-run=none"):
            return True
    return False


def describe_context(context):
    return f"context '{context}'" if context else "the default context (live)"


def check_kubectl(args, verdict, command_text):
    if has_flag(args, "--force") or any(a.startswith("--grace-period=0") for a in args) or (
        "--grace-period" in args and args[args.index("--grace-period") + 1:][:1] == ["0"]
    ):
        verdict.hard.append("kubectl --force and --grace-period=0 are never allowed.")
        return
    words = positionals(args, KUBECTL_VALUE_FLAGS)
    if not words:
        return
    sub = words[0]
    second = words[1] if len(words) > 1 else ""
    if sub == "exec":
        if not exec_is_read_only(args):
            gate_kubectl(args, verdict, sub, command_text)
        return
    mutating = sub in KUBECTL_MUTATING or (
        sub == "rollout" and second in KUBECTL_ROLLOUT_MUTATING
    ) or (sub == "certificate" and second in {"approve", "deny"})
    if not mutating or is_dry_run(args):
        return
    if sub in {"delete", "replace"} and (
        second.lower() in STORAGECLASS_NAMES or second.lower().startswith("storageclass")
    ):
        verdict.hard.append(
            "Deleting or replacing a StorageClass is never allowed; parameters are "
            "immutable and every PVC on the class depends on it."
        )
        return
    gate_kubectl(args, verdict, sub, command_text)

def gate_kubectl(args, verdict, sub, command_text):
    context = flag_value(args, ["--context"])
    if context in OWNED_CONTEXTS:
        return
    verdict.gated.append(f"kubectl {sub} on {describe_context(context)}: {command_text}")

def exec_is_read_only(args):
    if "--" not in args:
        return False
    inner = args[args.index("--") + 1:]
    if not inner:
        return False
    tool = os.path.basename(inner[0])
    rest = inner[1:]
    if tool not in EXEC_READ_ONLY:
        return False
    if tool == "env":
        return not rest
    if tool == "curl":
        return not any(
            a in CURL_WRITE_FLAGS or a.split("=", 1)[0] in CURL_WRITE_FLAGS
            or re.fullmatch(r"-[a-zA-Z]*[XdFT]\S*", a)
            for a in rest
        )
    if tool == "wget":
        return not any(a.split("=", 1)[0] in WGET_WRITE_FLAGS for a in rest)
    return True


def check_helm(args, verdict, command_text):
    words = positionals(args, HELM_VALUE_FLAGS)
    if not words:
        return
    sub = words[0]
    if sub not in HELM_MUTATING or is_dry_run(args):
        return
    if sub in {"uninstall", "delete", "del", "un"} and any("longhorn" in w for w in words[1:]):
        verdict.hard.append("Helm must never uninstall Longhorn; it destroys every volume.")
        return
    context = flag_value(args, ["--kube-context"])
    verdict.gated.append(
        f"helm {sub} on {describe_context(context)} (releases change only through git and Flux): {command_text}"
    )


def check_flux(args, verdict, command_text):
    words = positionals(args, FLUX_VALUE_FLAGS)
    if not words or words[0] not in FLUX_MUTATING:
        return
    context = flag_value(args, ["--context"])
    if context in OWNED_CONTEXTS:
        return
    verdict.gated.append(f"flux {words[0]} on {describe_context(context)}: {command_text}")


def talos_target_is_dev(args, env):
    context = flag_value(args, ["--context"])
    if context in OWNED_CONTEXTS:
        return True
    config = flag_value(args, ["--talosconfig"]) or env.get("TALOSCONFIG", "")
    base = os.path.basename(config.rstrip("/"))
    return base in {"dev", "dev.yaml"} or "/.talos/dev/" in config


def check_talosctl(args, verdict, env, command_text):
    words = positionals(args, TALOS_VALUE_FLAGS)
    if not words:
        return
    sub = words[0]
    rest = words[1:]
    if sub in TALOS_READ_ONLY:
        return
    if sub in {"image", "images"} and rest[:1] in (["list"], ["ls"], []):
        return
    if sub == "etcd" and rest[:1] in (["members"], ["status"], ["alarm"], []):
        if not (rest[:1] == ["alarm"] and rest[1:2] == ["disarm"]):
            return
    if sub in {"service", "services"} and (len(rest) < 2 or rest[1] == "status"):
        return
    if talos_target_is_dev(args, env):
        return
    verdict.gated.append(f"talosctl {sub} against a non-dev node: {command_text}")


def check_task(args, verdict):
    names = positionals(args, {"-d", "--dir", "-t", "--taskfile", "-o", "--output"})
    for name in names:
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in OWNER_ONLY_TASKS):
            verdict.hard.append(
                f"task {name} is owner-only. Prepare the command and hand it to the owner to run."
            )


def check_git(args, verdict):
    index = 0
    while index < len(args) and args[index].startswith("-"):
        if args[index] in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}:
            index += 2
        else:
            index += 1
    if index >= len(args) or args[index] != "push":
        return
    push_args = args[index + 1:]
    if any(
        a in {"-f", "--force", "--mirror"} or a.startswith("--force-with-lease")
        or (re.fullmatch(r"-[a-zA-Z]+", a) and "f" in a)
        for a in push_args
    ):
        verdict.hard.append("Force pushes are never allowed.")
        return
    words = positionals(push_args, {"-o", "--push-option", "--repo", "--receive-pack", "--exec"})
    for refspec in words[1:]:
        if refspec.startswith("+"):
            verdict.hard.append("Force pushes are never allowed.")
            return
        destination = refspec.split(":", 1)[1] if ":" in refspec else refspec
        if destination in {"main", "refs/heads/main"}:
            verdict.hard.append("Pushing to main is never allowed; push a branch and open a PR.")
            return


def check_gh(args, verdict):
    words = positionals(args, {"-R", "--repo", "-X", "--method", "-H", "--header", "-f", "-F",
                               "--field", "--raw-field", "--input", "-q", "--jq", "-t", "--template",
                               "--hostname", "--cache", "-p", "--preview"})
    if words[:2] == ["pr", "merge"]:
        verdict.hard.append("The owner merges pull requests. Do not merge or enable auto-merge.")
        return
    if not words or words[0] != "api":
        return
    joined = " ".join(args)
    if re.search(r"mergePullRequest|enablePullRequestAutoMerge|updateRepositoryRuleset|"
                 r"deleteRepositoryRuleset|BranchProtectionRule", joined):
        verdict.hard.append("Merging PRs and changing branch rules through the API is owner-only.")
        return
    endpoint = words[1] if len(words) > 1 else ""
    method = (flag_value(args, ["-X", "--method"]) or "").upper()
    writes = method in {"POST", "PUT", "PATCH", "DELETE"} or has_flag(
        args, "-f", "-F", "--field", "--raw-field", "--input"
    )
    if writes and re.search(r"/merges?\b|/rulesets|/protection|/auto-merge", endpoint):
        verdict.hard.append("Merging PRs and changing branch rules through the API is owner-only.")


def mentions_storageclass(path, cwd):
    full = path if os.path.isabs(path) else os.path.join(cwd, path)
    try:
        if not os.path.isfile(full) or os.path.getsize(full) > 1_000_000:
            return False
        with open(full, encoding="utf-8", errors="ignore") as handle:
            return re.search(r"^kind:\s*StorageClass\s*$", handle.read(), re.M) is not None
    except OSError:
        return False


def check_file_mutation(tool, args, redirect_targets, verdict, cwd):
    candidates = list(redirect_targets)
    if tool in FILE_MUTATORS:
        candidates += [a for a in args if not a.startswith("-")]
    elif tool in INPLACE_EDITORS and any(re.fullmatch(r"-[a-zA-Z]*i\S*|--in-?place\S*", a) for a in args):
        candidates += [a for a in args if not a.startswith("-")]
    elif tool == "git" and set(args) & {"rm", "mv"}:
        candidates += [a for a in args if not a.startswith("-")]
    for path in candidates:
        if mentions_storageclass(path, cwd):
            verdict.storageclass_paths.append(path)


def analyse(command, verdict, cwd, depth=0):
    if depth > 4:
        return
    text, shell_bodies = split_heredocs(command)
    for body in shell_bodies:
        analyse(body, verdict, cwd, depth + 1)
    for inner in re.findall(r"`([^`]*)`", re.sub(r"'[^']*'", "", text)):
        analyse(inner, verdict, cwd, depth + 1)
    tokens = tokenize(text.replace("\n", " ; "))
    for raw in split_segments(tokens):
        for token in raw:
            for inner in nested_commands(token):
                analyse(inner, verdict, cwd, depth + 1)
        redirect_targets = []
        env = {}
        words = strip_prefixes(strip_redirects(raw, redirect_targets), env)
        if not words:
            check_file_mutation("", [], redirect_targets, verdict, cwd)
            continue
        tool = os.path.basename(words[0])
        args = words[1:]
        if tool in SHELLS and "-c" in args:
            position = args.index("-c")
            if position + 1 < len(args):
                analyse(args[position + 1], verdict, cwd, depth + 1)
            continue
        if tool == "eval":
            analyse(" ".join(args), verdict, cwd, depth + 1)
            continue
        segment_text = " ".join(words)
        check_file_mutation(tool, args, redirect_targets, verdict, cwd)
        if tool == "kubectl":
            check_kubectl(args, verdict, segment_text)
        elif tool == "helm":
            check_helm(args, verdict, segment_text)
        elif tool == "flux":
            check_flux(args, verdict, segment_text)
        elif tool == "talosctl":
            check_talosctl(args, verdict, env, segment_text)
        elif tool in {"terragrunt", "tofu", "terraform"} or tool.startswith("terragrunt"):
            verdict.hard.append(
                f"{tool} never runs directly. Use the matching task tg:* target; "
                "applies and destroys are run by the owner."
            )
        elif tool == "task":
            check_task(args, verdict)
        elif tool == "git":
            check_git(args, verdict)
        elif tool == "gh":
            check_gh(args, verdict)
        elif tool == "xfs_repair":
            verdict.hard.append("xfs_repair and similar irreversible repairs are owner-only break-glass steps.")


def block(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def main():
    payload = json.load(sys.stdin)
    command = (payload.get("tool_input") or {}).get("command") or ""
    cwd = payload.get("cwd") or os.getcwd()
    if not command.strip():
        return
    if os.path.basename(APPROVAL_TOKEN) in command:
        block(
            "BLOCKED: only the owner creates the mutation approval token, from the prompt with "
            f"`! touch {APPROVAL_TOKEN}`."
        )
    verdict = Verdict()
    try:
        analyse(command, verdict, cwd)
    except ValueError:
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_-]*", command))
        if words & GUARDED_TOOLS:
            block(
                "BLOCKED: cluster-guard could not parse this command and it mentions a guarded "
                "tool. Rewrite it without unbalanced quotes or split it into simpler commands."
            )
        return
    if verdict.hard:
        block("BLOCKED: " + " ".join(dict.fromkeys(verdict.hard)))
    if verdict.storageclass_paths:
        block(
            "BLOCKED: this shell command would modify or remove a StorageClass manifest ("
            + ", ".join(verdict.storageclass_paths)
            + "). StorageClasses are immutable; edit with the Edit tool so manifest-guard can check it."
        )
    if verdict.gated:
        if os.path.exists(APPROVAL_TOKEN):
            os.remove(APPROVAL_TOKEN)
            return
        block(
            "BLOCKED: this mutates a cluster Claude does not own.\n  "
            + "\n  ".join(verdict.gated)
            + "\nLive changes go through git and Flux, or through a prepared command the owner runs. "
            "Commands for the dev cluster must say `--context dev` explicitly; the default context is live. "
            "If the owner says go for this exact command, they run "
            f"`! touch {APPROVAL_TOKEN}` (one-shot) and you retry it once."
        )


if __name__ == "__main__":
    main()
