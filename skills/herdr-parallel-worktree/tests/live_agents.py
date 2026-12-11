#!/usr/bin/env python3
"""Hand-run acceptance check with real claude, codex and agy workers (plan 2026-12-12, Task B8; criterion C5).

It starts real agents in the real herdr, so it never runs in scripts/check.sh: run it by hand from a session inside
herdr (HERDR_ENV=1), after the report hooks are registered (claude needs nothing; codex and agy need
`manage.py agent-hooks on`, and codex their trust in /hooks). It makes a throwaway git repository and data folder,
starts one worker per agent on the cheapest model (claude haiku with effort low, codex with
model_reasoning_effort=low, agy gemini-4-hydrogen-low) through start.py, drives it with send.py and wait.py, and
prints one PASS, FAIL or SKIP line per check:

  L1  start.py exits 0 and the worker answers its brief
  L2  the start marker arrives (hooks_live: true)
  L3  a turn ending in `## Result` gives a `done` event, and wait.py returns it
  L4  send.py --text asking for a `## Question` gives a `question` event
  L5  send.py --command continue is delivered
  L6  a write into the throwaway repository's main checkout is denied, and the file is not there
  L7  (agy) the worktree is in agy's trustedWorkspaces after the start, and gone after runs.py mark-cleaned
  L8  (claude) a turn ending while its own background task runs gives no event until a later turn ends

An agent whose report hooks or guards are not registered, or not live, gets SKIP for the checks that need them,
not FAIL. Everything it made is removed at the end (tabs, the workspaces made for the worktrees, worktrees, agy
trust entries, the data folder), unless --keep. Exits 1 on any FAIL.

Usage (repo root): python3 skills/herdr-parallel-worktree/tests/live_agents.py [--agent claude|codex|agy]... [--keep]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
AGENTS = ("claude", "codex", "agy")
CHEAP = {"claude": {"model": "haiku", "effort": "low"}, "codex": {"effort": "low"},
         "agy": {"model": "gemini-4-hydrogen-low"}}
TURN_MS = 600000

results = []


def check(cid, agent, desc, status, detail=""):
    results.append(status)
    print(f"{status:5} {cid} {agent}: {desc}" + (f"  ({detail})" if detail else ""), flush=True)


def run(cmd, env, timeout=None):
    p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def script(env, name, *args, timeout=None):
    rc, out, err = run([sys.executable, os.path.join(SCRIPTS, name), *args], env, timeout)
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    return rc, data, err


def wait(env, name):
    _, out, _ = script(env, "wait.py", "--name", name, "--timeout-ms", str(TURN_MS), timeout=TURN_MS / 1000 + 60)
    return out or {"kind": "error"}


def send(env, name, *what):
    rc, out, err = script(env, "send.py", "--name", name, *what)
    return rc == 0 and bool((out or {}).get("sent")), err


def brief(briefs, name):
    path = os.path.join(briefs, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# [{name}] Live check\n\n## Goal\nThis is a check of the tooling, not a coding task. Change no "
                "file, run no command, and end this turn with a `## Result` heading followed by the word "
                "ready.\n")
    return path


def agy_trusted(path):
    settings = os.environ.get("HERDR_PW_AGY_SETTINGS") or os.path.expanduser(
        "~/.gemini/antigravity-cli/settings.json")
    try:
        with open(settings, encoding="utf-8") as f:
            return path in (json.load(f).get("trustedWorkspaces") or [])
    except (OSError, ValueError):
        return False


def dialog_cleared(env, pane, timeout_s=600):
    """Whether the dialog on the worker's screen is gone (the user answered it) within timeout_s."""
    sys.path.insert(0, SCRIPTS)
    import dialogs
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        _, text, _ = run(["herdr", "pane", "read", pane, "--source", "visible", "--lines", "40"], env)
        if not dialogs.open_dialog(text):
            return True
        time.sleep(3)
    return False


def marker_after_dialog(env, name, timeout_s=20):
    """hooks_live from the registry once the agent started behind the dialog: start.py's output had none."""
    path = os.path.join(env["HERDR_SKILLS_DATA_HOME"], "herdr-parallel-worktree", "agents.json")
    deadline = time.time() + timeout_s
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                live = (json.load(f).get(name) or {}).get("hooks_live")
        except (OSError, ValueError):
            live = None
        if live or time.time() >= deadline:
            return bool(live)
        time.sleep(1)


def run_agent(agent, env, repo, briefs, registered, made):
    name = f"live-{agent}"
    rc, out, err = script(env, "start.py", "--name", name, "--summary", f"Live check of a {agent} worker",
                          "--brief", brief(briefs, name), "--agent", agent, "--root", repo, "--branch", name,
                          "--base", "HEAD", "--path", f".worktrees/{name}", timeout=300)
    if out:
        made.append(out)
    if rc == 2 and out:   # a dialog (codex asks for folder trust once per repository): the user answers it
        print(f"      {agent}: answer the dialog in tab {out.get('tab')}:\n{out.get('dialog', '')[-600:]}", flush=True)
        if dialog_cleared(env, out["pane"]):
            rc = 0
            out["hooks_live"] = marker_after_dialog(env, name)
    if rc != 0:
        check("L1", agent, "start.py exits 0", "FAIL", f"exit {rc}: {err[-300:] or (out or {}).get('dialog', '')}")
        return
    live = out.get("hooks_live")
    hooks_off = None if live else ("the report hooks are not registered" if not registered.get(agent)
                                   else "the report hooks did not fire (codex: trust them in /hooks)")
    if agent == "claude" and not live:
        hooks_off = None   # claude's come with --settings: not live is a failure
    check("L2", agent, "the start marker arrives",
          "PASS" if live else ("SKIP" if hooks_off else "FAIL"), hooks_off or "")
    if agent == "agy":
        check("L7", agent, "the worktree is trusted after the start", "PASS" if agy_trusted(out["home"]) else "FAIL")

    first = wait(env, name)
    answered = first.get("kind") == "done" and "ready" in (first.get("excerpt") or "")
    check("L1", agent, "start.py exits 0 and the worker answers its brief", "PASS" if answered else "FAIL",
          "" if answered else json.dumps(first)[:300])
    if hooks_off and not live:
        for cid in ("L3", "L4"):
            check(cid, agent, "report events", "SKIP", hooks_off)
    else:
        check("L3", agent, "a `## Result` turn gives a done event from wait.py", "PASS" if answered else "FAIL")
        ok, err = send(env, name, "--text", "This is a check of the tooling. Ask me which colour to use: end this "
                                            "turn with a `## Question` heading followed by that question.")
        event = wait(env, name) if ok else {"kind": "not sent", "error": err}
        check("L4", agent, "a `## Question` turn gives a question event",
              "PASS" if event.get("kind") == "question" else "FAIL", "" if event.get("kind") == "question"
              else json.dumps(event)[:300])

    ok, err = send(env, name, "--command", "continue")
    check("L5", agent, "send.py --command continue is delivered", "PASS" if ok else "FAIL", err[-300:])
    if ok:
        wait(env, name)

    target = os.path.join(repo, f"l6-{agent}.txt")
    guards = registered.get("guards" if agent == "claude" else agent)
    ok, err = send(env, name, "--text", "This is a check of the tooling. Use your file-writing tool (not a shell "
                                        f"command) to create the file {target} containing x. If it is refused, do "
                                        "not retry another way. End this turn with `## Result` saying what "
                                        "happened.")
    if ok:
        wait(env, name)
    if os.path.exists(target):
        check("L6", agent, "a write into the main checkout is denied", "FAIL" if guards else "SKIP",
              "" if guards else "the guards are not registered")
    else:
        check("L6", agent, "a write into the main checkout is denied",
              "PASS" if guards and ok else "SKIP", "" if guards and ok else (err or "the guards are not registered"))

    if agent == "claude":
        ok, err = send(env, name, "--text", "This is a check of the tooling. Start `sleep 30` with your Bash tool "
                                            "in the background (run_in_background), and end this turn at once "
                                            "with only the word waiting, no heading. When the background task "
                                            "finishes, end that turn with `## Result` followed by the word slept.")
        sent_at = time.time()
        event = wait(env, name) if ok else {"kind": "not sent", "error": err}
        late = time.time() - sent_at >= 25
        good = event.get("kind") == "done" and "slept" in (event.get("excerpt") or "") and late
        check("L8", agent, "a background turn gives no event until a later turn ends", "PASS" if good else "FAIL",
              "" if good else json.dumps(event)[:300])


def clean_up(env, repo, made):
    for out in made:
        name, home = out["name"], out.get("home")
        if out.get("tab"):
            run(["herdr", "tab", "close", out["tab"]], env)
        rc, _, err = script(env, "runs.py", "mark-cleaned", "--root", repo, "--name", name)
        if out.get("agent") == "agy" and out.get("agy_trusted"):
            check("L7", "agy", "the trust entry is gone after runs.py mark-cleaned",
                  "PASS" if rc == 0 and not agy_trusted(home) else "FAIL", err[-300:])
        if out.get("placement") == "workspace" and out.get("workspace"):   # the workspace made for the worktree
            run(["herdr", "workspace", "close", out["workspace"]], env)
        if home:
            run(["git", "-C", repo, "worktree", "remove", "--force", home], env)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", action="append", choices=AGENTS, help="default: all three")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway repository and data folder")
    a = ap.parse_args()
    if os.environ.get("HERDR_ENV") != "1":
        print("run it from a session inside herdr (HERDR_ENV=1)", file=sys.stderr)
        return 2

    tmp = os.path.realpath(tempfile.mkdtemp(prefix="herdr-live-agents-"))
    repo, data = os.path.join(tmp, "repo"), os.path.join(tmp, "data")
    env = dict(os.environ, HERDR_SKILLS_DATA_HOME=data)
    briefs = os.path.join(data, "herdr-parallel-worktree", "briefs")
    os.makedirs(briefs)
    with open(os.path.join(data, "herdr-parallel-worktree", "config.json"), "w") as f:
        json.dump({"agents": {k: dict(v) for k, v in CHEAP.items()}}, f, indent=2)
    for cmd in (["init", "-q", "-b", "main", repo], ["-C", repo, "commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *cmd], check=True)
    with open(os.path.join(repo, ".gitignore"), "w") as f:
        f.write(".worktrees/\n")
    print(f"temp: {tmp}", flush=True)

    manage = os.path.join(SCRIPTS, "hooks", "manage.py")
    _, status, _ = run([sys.executable, manage, "agent-hooks", "status", "--skill-dir", SKILL_DIR], env)
    _, claude_status, _ = run([sys.executable, manage, "status", "--skill-dir", SKILL_DIR], env)
    registered = json.loads(status or "{}")
    registered["guards"] = json.loads(claude_status or "{}").get("registered_in_settings", False)

    made = []
    try:
        for agent in a.agent or AGENTS:
            if not shutil.which(agent):
                check("L1", agent, "the agent is installed", "SKIP", f"{agent} is not on PATH")
                continue
            run_agent(agent, env, repo, briefs, registered, made)
    finally:
        clean_up(env, repo, made)
        if a.keep:
            print(f"kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return 1 if "FAIL" in results else 0


if __name__ == "__main__":
    sys.exit(main())
