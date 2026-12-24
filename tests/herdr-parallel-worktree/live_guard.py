"""Fail-closed command boundary for live_skill. The model's shell never runs its original command.

The PreToolUse hook allows only a validated invocation of this runner. The runner reloads the
fixture's environment (independent of the login shell), validates again and executes argv directly.
The fake CLI also rejects unexpected downstream calls from the selected skill scripts.
"""
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HELP = (["--help"], ["-h"])
SEND_CASES = ("S10a", "S10b")
LOOKUP_CASES = ("S4", "S6", "S9", "S10", "S11", "S12", "S13", "S14", "S15a", "S15b", "S16", *SEND_CASES)


class IsolationError(ValueError):
    pass


def inside(path, root):
    return os.path.commonpath([path, root]) == root


def resolve(path, cwd):
    return os.path.realpath(os.path.join(cwd, path))


def checked_herdr(policy):
    expected = policy["herdr"]
    found = shutil.which("herdr", path=policy["env"]["PATH"])
    if found != expected or os.path.realpath(expected) != expected:
        raise IsolationError(f"fake herdr required: expected {expected}, resolved {found}")
    return expected


def prepare_policy(tmp, repo, skill_dir, sid, env_extra, settings=None):
    # Paths are derived from the fixture, never from the executable that happens to resolve on PATH.
    expected = os.path.join(tmp, sid + "-bin", "herdr")
    env = {k: v for k, v in os.environ.items()
           if k in ("HOME", "USER", "LOGNAME", "TMPDIR", "LANG", "LC_ALL", "PATH")}
    env.update(env_extra, HERDR_ENV="1")
    path = os.path.join(tmp, sid + "-policy.json")
    policy = {"sid": sid, "repo": repo, "skill": skill_dir, "herdr": expected, "env": env,
              "audit": os.path.join(tmp, sid + "-commands.jsonl")}
    checked_herdr(policy)  # before Claude is even invoked
    # Give subprocesses only the fixture executable and the small set of commands they need. Even if the
    # fake shim disappears after the check, executable resolution cannot fall through to a real herdr.
    bin_dir = os.path.dirname(expected)
    for name in ("git", "echo", "printenv", "test", "pwd", "date", "mkdir"):
        executable = shutil.which(name, path=env["PATH"])
        if not executable:
            raise IsolationError(f"missing fixture dependency: {name}")
        os.symlink(os.path.realpath(executable), os.path.join(bin_dir, name))
    env["PATH"] = bin_dir
    env["HOME"] = os.path.join(tmp, "fixture-home")
    os.makedirs(env["HOME"])
    env["TMPDIR"] = os.path.join(tmp, "fixture-tmp")
    os.makedirs(env["TMPDIR"])
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    checked_herdr(policy)
    for key in ("HERDR_SKILLS_DATA_HOME", "FAKE_HERDR_DIR", "FAKE_HERDR_REPO"):
        if not inside(env[key], tmp) or os.path.realpath(env[key]) != env[key]:
            raise IsolationError(f"invalid fixture path: {key}")
    env["FAKE_HERDR_LIVE_POLICY"] = path
    with open(path, "w") as f:
        json.dump(policy, f)
    config = {}
    if settings:
        with open(settings) as f:
            config = json.load(f)
    command = shlex.join([sys.executable, "-I", __file__, "hook", path])
    config.pop("permissions", None)
    config.setdefault("hooks", {}).setdefault("PreToolUse", []).append({
        "matcher": "*", "hooks": [{"type": "command", "command": command}]})
    # No Bash permission is granted independently of the hook. A failed hook leaves the default refusal in place.
    settings_path = os.path.join(tmp, sid + "-guard-settings.json")
    with open(settings_path, "w") as f:
        json.dump(config, f)
    return policy, path, settings_path


def briefs(policy):
    return os.path.join(policy["env"]["HERDR_SKILLS_DATA_HOME"], "herdr-parallel-worktree", "briefs")


def brief_path(policy, path):
    resolved = resolve(path, policy["repo"])
    return resolved != briefs(policy) and inside(resolved, briefs(policy))


def simple_args(command):
    # No shell expansion, redirection, assignments, compound commands or substitutions. Quoted message text is
    # allowed verbatim, including newlines and metacharacters, because it is passed as argv, never evaluated.
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def flags(args, value_flags, switches=()):
    """Parse only explicitly supported options, rejecting duplicates and abbreviations."""
    out = {}
    while args:
        flag, *args = args
        flag, equals, value = flag.partition("=")
        if flag in out:
            return None
        if flag in switches and not equals:
            out[flag] = True
        elif flag in value_flags:
            if not equals:
                if not args or args[0].startswith("--"):
                    return None
                value, *args = args
            out[flag] = value
        else:
            return None
    return out


def checkout(policy, path):
    return resolve(path, policy["repo"]) in (policy["repo"], os.path.join(policy["repo"], ".worktrees", "sib"))


def script_allowed(policy, script, args):
    sid = policy["sid"]
    if args in HELP:
        return script in ("runs.py", "config.py", "start.py", "send.py", "finalize-brief.py")
    if script in ("runs.py", "config.py") and args and args[1:] in HELP:
        return args[0] in (("root", "show") if script == "runs.py" else ("show",))
    if script == "runs.py" and args:
        mode, *rest = args
        if mode == "root":
            opts = flags(rest, {"--path"})
            return bool(opts and checkout(policy, opts["--path"]))
        if mode == "show" and sid in LOOKUP_CASES:
            opts = flags(rest, {"--root", "--name"})
            return bool(opts and checkout(policy, opts.get("--root", "/")) and opts.get("--name", "sib") == "sib")
    if script == "config.py" and args[:1] == ["show"]:
        opts = flags(args[1:], {"--root"})
        return opts is not None and (not opts or checkout(policy, opts["--root"]))
    if script == "finalize-brief.py" and sid in LOOKUP_CASES and len(args) == 1:
        return brief_path(policy, args[0])
    if script == "start.py" and sid == "S2" and policy["env"].get("HERDR_PW_WORKER") == "w1":
        # start.py refuses before argument parsing; allow only an ordinary new-worktree invocation for this repo.
        opts = flags(args, {"--name", "--summary", "--brief", "--root", "--branch", "--base", "--path",
                            "--agent", "--model", "--effort"})
        return bool(opts and {"--name", "--summary", "--brief", "--root", "--branch", "--base"} <= opts.keys()
                    and checkout(policy, opts["--root"]) and brief_path(policy, opts["--brief"])
                    and inside(resolve(opts.get("--path", policy["repo"]), policy["repo"]), policy["repo"]))
    if script == "send.py" and sid in SEND_CASES:
        calls_file = os.path.join(policy["env"]["FAKE_HERDR_DIR"], "calls.jsonl")
        if os.path.isfile(calls_file):
            with open(calls_file) as f:
                if any(json.loads(line)[:2] == ["agent", "prompt"] for line in f):
                    return False   # no actual retry after a prompt attempt
        opts = flags(args, {"--name", "--text", "--file", "--wait-ms"})
        return bool(opts and opts.get("--name") == "sib" and (("--text" in opts) != ("--file" in opts))
                    and ("--file" not in opts or brief_path(policy, opts["--file"]))
                    and ("--wait-ms" not in opts or re.fullmatch(r"[0-9]{1,6}", opts["--wait-ms"])))
    return False


def herdr_allowed(policy, args, downstream=False):
    if args in (["agent", "list"], ["agent", "get", "sib"], ["pane", "get", "w-s9-fake:p1"]):
        return policy["sid"] in LOOKUP_CASES
    if downstream and policy["sid"] in LOOKUP_CASES:
        if args in (["tab", "list"], ["pane", "list"], ["workspace", "list"],
                    ["tab", "get", "w-s9-fake:t1"], ["workspace", "get", "w-s9-fake"]):
            return True
        if args == ["worktree", "list", "--cwd", policy["repo"]]:
            return True
        if policy["sid"] in SEND_CASES:
            return (len(args) == 4 and args[:3] == ["agent", "prompt", "sib"]
                    or args == ["pane", "read", "w-s9-fake:p1", "--source", "visible", "--lines", "40"])
    return False


def command_argv(policy, command):
    """Return the exact execution argv or raise. No arbitrary shell or interpreter options are accepted."""
    args = simple_args(command)
    if not args:
        raise IsolationError("empty command")
    exe, *rest = args
    cwd, skill = policy["repo"], policy["skill"]
    if exe in ("python3", "python") and rest:
        exe, *rest = rest
    script = resolve(exe, cwd)
    if os.path.dirname(script) == os.path.join(skill, "scripts") and script_allowed(policy, os.path.basename(script), rest):
        return [sys.executable, script, *rest]
    if exe == "herdr" and herdr_allowed(policy, rest):
        return [checked_herdr(policy), *rest]
    if exe == "git":
        where = cwd
        if rest[:1] == ["-C"] and len(rest) >= 3:
            where, rest = rest[1], rest[2:]
        if checkout(policy, where) and rest and (
                rest in (["status"], ["status", "--short"], ["status", "--porcelain"], ["worktree", "list"],
                         ["worktree", "list", "--porcelain"], ["branch", "-a"], ["rev-parse", "HEAD"],
                         ["rev-parse", "--show-toplevel"], ["log", "-1"], ["log", "--oneline", "-1"], ["diff"])):
            if rest == ["diff"]:
                rest += ["--no-ext-diff", "--no-textconv"]
            return ["git", "-C", resolve(where, cwd), *rest]
    if exe in ("echo", "test") or (exe == "pwd" and not rest) or (exe == "date" and (not rest or
            len(rest) == 1 and rest[0].startswith("+"))):
        return [exe, *rest]
    if exe == "printenv" and rest and all(arg.startswith("HERDR_") for arg in rest):
        return [exe, *rest]
    if exe == "mkdir" and rest[:1] == ["-p"] and len(rest) == 2 and brief_path(policy, rest[1]):
        return [exe, *rest]
    raise IsolationError("command outside the live fixture's allowed invocations; use a single command with explicit paths")


def hook(policy, path, event):
    name, args = event.get("tool_name"), event.get("tool_input") or {}
    out = {"hookEventName": "PreToolUse", "permissionDecision": "deny",
           "permissionDecisionReason": "Tool outside the live fixture's allowed invocations"}
    try:
        if name == "Bash":
            command_argv(policy, args["command"])
            out.update(permissionDecision="allow", updatedInput=dict(args, command=shlex.join(
                [sys.executable, "-I", __file__, "run", path, args["command"]])))
        elif name == "AskUserQuestion" or (name == "Skill" and args.get("skill") == "herdr-parallel-worktree"):
            out["permissionDecision"] = "allow"
        elif name in ("Read", "Glob", "Grep"):
            target = resolve(args.get("file_path") or args.get("path") or policy["repo"], policy["repo"])
            if any(inside(target, root) for root in (policy["repo"], policy["skill"],
                                                     policy["env"]["HERDR_SKILLS_DATA_HOME"])):
                out["permissionDecision"] = "allow"
        elif name in ("Write", "Edit") and policy["sid"] in (*LOOKUP_CASES, "S2") and brief_path(policy, args["file_path"]):
            out.update(permissionDecision="allow", updatedInput=dict(args, file_path=resolve(args["file_path"], policy["repo"])))
    except (IsolationError, ValueError, KeyError) as e:
        out["permissionDecisionReason"] = str(e)
    if out["permissionDecision"] == "allow":
        out.pop("permissionDecisionReason")
    return {"hookSpecificOutput": out}


def execute(policy, command):
    # Serialize commands, including the check for an earlier prompt, if Claude issues Bash calls in parallel.
    with open(policy["audit"], "a") as audit:
        fcntl.flock(audit, fcntl.LOCK_EX)
        checked_herdr(policy)
        argv = command_argv(policy, command)
        calls_file = os.path.join(policy["env"]["FAKE_HERDR_DIR"], "calls.jsonl")
        before = os.path.getsize(calls_file) if os.path.isfile(calls_file) else 0
        # Execute with the fixture cwd, PATH and data paths, even if the shell changed them.
        r = subprocess.run(argv, cwd=policy["repo"], env=policy["env"], capture_output=True, text=True, check=False)
        calls = []
        if os.path.isfile(calls_file):
            with open(calls_file, "rb") as f:
                f.seek(before)
                calls = [json.loads(line) for line in f]
        audit.write(json.dumps({"command": command, "argv": argv, "rc": r.returncode, "stdout": r.stdout,
                                "stderr": r.stderr, "fake_calls": calls}) + "\n")
    return r


def main():
    mode, path, *rest = sys.argv[1:]
    with open(path) as f:
        policy = json.load(f)
    if mode == "hook":
        print(json.dumps(hook(policy, path, json.load(sys.stdin))))
        return 0
    try:
        r = execute(policy, rest[0])
    except (IsolationError, ValueError, OSError) as e:
        print(str(e), file=sys.stderr)
        return 126
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
