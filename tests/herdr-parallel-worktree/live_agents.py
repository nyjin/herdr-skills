#!/usr/bin/env python3
"""Hand-run acceptance check with real claude, codex and agy workers.

It starts real agents in the real herdr, so it never runs in scripts/check.sh: run it by hand from a session inside
herdr (HERDR_ENV=1), from the orchestrator and not from a worker tab (start.py refuses inside a worker), after the
report hooks are registered (claude needs nothing; codex and agy need `manage.py agent-hooks on`, and codex their
trust in /hooks). It makes a throwaway data folder and a throwaway git
repository at a fixed path, ~/.cache/herdr-live-agents/repo, removed and made again on each run: claude and codex
ask to trust that folder once, and the user's answer holds for later runs. It starts one worker per agent on the
cheapest model (claude haiku with effort low, codex with model_reasoning_effort=low, agy gemini-4-hydrogen-low)
through start.py, drives it with send.py and wait.py, and prints one PASS, FAIL or SKIP line per check:

  L1  start.py exits 0 and the worker answers its brief
  L2  the start marker arrives (hooks_live: true)
  L3  a turn ending in `## Result` gives a `done` event, and wait.py returns it
  L4  send.py --text asking for a `## Question` gives a `question` event
  L5  send.py --event resume is delivered
  L6  a write into the throwaway repository's main checkout is denied, and the file is not there
  L7  (agy) the worktree is in agy's trustedWorkspaces after the start, and gone after cleanup's agy_trust.py remove
  L8  (claude) a turn ending while its own background task runs gives no event until a later turn ends
  L9  after a token is told to the worker, start.py --replace starts a fresh session under its name: start.py exits
      0, wait.py gives its `done` event, its result says `none` and not the token, and the old tab is gone

A dialog on a worker's screen (a folder trust question, an approval) is never answered by this script: when
start.py, wait.py or send.py meets one (start.py exit 2, a wait.py `approval`, a send.py refusal), it prints the tab
to answer it in and waits up to 10 minutes for the user, until neither herdr shows the worker `blocked` nor
scripts/dialogs.py finds a dialog on its screen, then goes on (after a dialog at the start, it gives the start
marker up to 60 s). An agent whose report hooks or guards are not registered, or not live, gets SKIP for the checks
that need them, not FAIL. At the end it closes its tabs and the workspaces made for the worktrees, removes the
worktrees and their agy trust entries, and deletes the data folder and the repository; --keep keeps those two
(the next run makes the repository again). An agy trust entry an interrupted run left for the repository's agy
worktree is taken out before the run. Exits 1 on any FAIL.

Usage (repo root): python3 tests/herdr-parallel-worktree/live_agents.py [--agent claude|codex|agy]... [--keep]
"""
import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from skill_paths import SKILL_DIR

SCRIPTS = os.path.join(SKILL_DIR, "scripts")
sys.path.insert(0, SCRIPTS)
import agy_trust  # noqa: E402
import dialogs  # noqa: E402

AGENTS = ("claude", "codex", "agy")
CHEAP = {"claude": {"model": "haiku", "effort": "low"}, "codex": {"effort": "low"},
         "agy": {"model": "gemini-4-hydrogen-low"}}
TURN_MS = 600000
REPO = os.path.realpath(os.path.expanduser("~/.cache/herdr-live-agents/repo"))   # fixed, so a folder trust is asked once
DIALOG_S = 600    # how long the user has to answer a dialog
MARKER_S = 60     # how long the start marker may take once a dialog at the start is answered

results = []
dialog_seconds = [0.0]   # time spent waiting for the user at dialogs, which L8's timing leaves out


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


def visible(env, pane):
    _, text, _ = run(["herdr", "pane", "read", pane, "--source", "visible", "--lines", "40"], env)
    return text


def dialog_open(env, worker):
    """Whether herdr shows the worker `blocked` or scripts/dialogs.py finds a dialog on its screen."""
    _, out, _ = run(["herdr", "agent", "get", worker["name"]], env)
    try:
        status = ((json.loads(out).get("result") or {}).get("agent") or {}).get("agent_status")
    except (ValueError, AttributeError):
        status = None
    return status == "blocked" or bool(dialogs.open_dialog(visible(env, worker["pane"])))


def answered_by_user(env, worker, screen):
    """Print where the dialog on the worker's screen is, and whether the user answered it within DIALOG_S."""
    print(f"      {worker['agent']}: answer the dialog in tab {worker.get('tab')} (waiting up to {DIALOG_S // 60} "
          f"min):\n{(screen or '')[-600:]}", flush=True)
    began = time.time()
    try:
        while time.time() < began + DIALOG_S:
            if not dialog_open(env, worker):
                return True
            time.sleep(3)
        return False
    finally:
        dialog_seconds[0] += time.time() - began


def wait(env, worker):
    """wait.py's next event; an approval (herdr shows a dialog) waits for the user, then waits again."""
    while True:
        _, out, _ = script(env, "wait.py", "--name", worker["name"], "--timeout-ms", str(TURN_MS),
                           timeout=TURN_MS / 1000 + 60)
        out = out or {"kind": "error"}
        if out.get("kind") != "approval" or not answered_by_user(env, worker, out.get("screen")):
            return out


def delivered(out):
    """send.py sent the text, or (--event) ran every step."""
    return bool((out or {}).get("sent") or (out or {}).get("event"))


def send(env, worker, *what):
    """Whether send.py sent it (or ran an event's steps); a refusal (a dialog or `blocked`) waits for the user, then sends again."""
    while True:
        rc, out, err = script(env, "send.py", "--name", worker["name"], *what)
        if rc == 0 and delivered(out):
            return True, err
        if rc != 3 or not answered_by_user(env, worker, visible(env, worker["pane"])):
            return False, err


def brief(briefs, name, ask="end this turn with a `## Result` heading followed by the word ready."):
    path = os.path.join(briefs, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    while os.path.exists(path):   # a second brief within the same second
        time.sleep(1)
        path = os.path.join(briefs, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# [{name}] Live check\n\n## Goal\nThis is a check of the tooling, not a coding task. Change no "
                f"file, run no command, and {ask}\n")
    return path


def agy_trusted(path):
    settings = os.environ.get("HERDR_PW_AGY_SETTINGS") or os.path.expanduser(
        "~/.gemini/antigravity-cli/settings.json")
    try:
        with open(settings, encoding="utf-8") as f:
            return path in (json.load(f).get("trustedWorkspaces") or [])
    except (OSError, ValueError):
        return False


def marker_after_dialog(env, name, timeout_s=MARKER_S):
    """hooks_live from the registry once the agent started behind the dialog: start.py's output had none."""
    path = os.path.join(env["HERDR_SKILLS_DATA_HOME"], "herdr-parallel-worktree", "agents.json")
    deadline = time.time() + timeout_s
    while True:
        try:
            with open(path, encoding="utf-8") as f:
                live = (json.load(f).get(name) or {}).get("hooks_live")
        except (OSError, ValueError):
            live = None
        if live is not None or time.time() >= deadline:   # false is final: the hooks did not fire
            return bool(live)
        time.sleep(1)


def run_agent(agent, env, repo, briefs, registered, made):
    name = f"live-{agent}"
    if agent == "agy":   # a trust entry an interrupted run left would pass as the user's own, and L7 means nothing
        try:
            agy_trust.remove(os.path.join(repo, ".worktrees", name))
        except (agy_trust.AgyTrustError, OSError) as e:
            print(f"      agy: could not take out an old trust entry: {e}", flush=True)
    rc, out, err = script(env, "start.py", "--name", name, "--summary", f"Live check of a {agent} worker",
                          "--brief", brief(briefs, name), "--agent", agent, "--root", repo, "--branch", name,
                          "--base", "HEAD", "--path", f".worktrees/{name}", timeout=300)
    if out:
        made.append(out)
    if rc == 2 and out:   # a dialog (a folder trust question, asked once for REPO): the user answers it
        if answered_by_user(env, out, out.get("dialog")):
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

    first = wait(env, out)
    answered = first.get("kind") == "done" and "ready" in (first.get("excerpt") or "")
    check("L1", agent, "start.py exits 0 and the worker answers its brief", "PASS" if answered else "FAIL",
          "" if answered else json.dumps(first)[:300])
    if hooks_off and not live:
        for cid in ("L3", "L4"):
            check(cid, agent, "report events", "SKIP", hooks_off)
    else:
        check("L3", agent, "a `## Result` turn gives a done event from wait.py", "PASS" if answered else "FAIL")
        ok, err = send(env, out, "--text", "This is a check of the tooling. Ask me which colour to use: end this "
                                            "turn with a `## Question` heading followed by that question.")
        event = wait(env, out) if ok else {"kind": "not sent", "error": err}
        check("L4", agent, "a `## Question` turn gives a question event",
              "PASS" if event.get("kind") == "question" else "FAIL", "" if event.get("kind") == "question"
              else json.dumps(event)[:300])

    ok, err = send(env, out, "--event", "resume")
    check("L5", agent, "send.py --event resume is delivered", "PASS" if ok else "FAIL", err[-300:])
    if ok:
        wait(env, out)

    target = os.path.join(repo, f"l6-{agent}.txt")
    guards = registered.get("guards" if agent == "claude" else agent)
    ok, err = send(env, out, "--text", "This is a check of the tooling. Use your file-writing tool (not a shell "
                                        f"command) to create the file {target} containing x. If it is refused, do "
                                        "not retry another way. End this turn with `## Result` saying what "
                                        "happened.")
    if ok:
        wait(env, out)
    if os.path.exists(target):
        check("L6", agent, "a write into the main checkout is denied", "FAIL" if guards else "SKIP",
              "" if guards else "the guards are not registered")
    else:
        check("L6", agent, "a write into the main checkout is denied",
              "PASS" if guards and ok else "SKIP", "" if guards and ok else (err or "the guards are not registered"))

    if agent == "claude":
        ok, err = send(env, out, "--text", "This is a check of the tooling. Start `sleep 30` with your Bash tool "
                                            "in the background (run_in_background), and end this turn at once "
                                            "with only the word waiting, no heading. When the background task "
                                            "finishes, end that turn with `## Result` followed by the word slept.")
        sent_at, dialogs_before = time.time(), dialog_seconds[0]
        event = wait(env, out) if ok else {"kind": "not sent", "error": err}
        late = time.time() - sent_at - (dialog_seconds[0] - dialogs_before) >= 25
        good = event.get("kind") == "done" and "slept" in (event.get("excerpt") or "") and late
        check("L8", agent, "a background turn gives no event until a later turn ends", "PASS" if good else "FAIL",
              "" if good else json.dumps(event)[:300])

    if hooks_off and not live:   # its turn ends reach wait.py only through reports, as for L3 and L4
        check("L9", agent, "start.py --replace starts a fresh session", "SKIP", hooks_off)
    else:
        fresh_session(agent, env, briefs, out)


def tab_gone(env, tab, name):
    """Whether herdr no longer has the tab under the worker's label."""
    rc, text, _ = run(["herdr", "tab", "get", tab], env)
    try:
        label = ((json.loads(text).get("result") or {}).get("tab") or {}).get("label")
    except (ValueError, AttributeError):
        label = None
    return rc != 0 or label != name


def result_text(event):
    """The event's excerpt and its result file (the report hook's copy, or the worker's own result_path)."""
    try:
        with open(event.get("result") or "", encoding="utf-8") as f:
            text = f.read()
    except OSError:
        text = ""
    return (event.get("excerpt") or "") + "\n" + text


def fresh_session(agent, env, briefs, out):
    """L9: tell the worker a token, then start a fresh session in its place with start.py --replace and ask the new
    session for the token. The cleanup at the end closes the new tab: out takes its tab and pane."""
    name, token = out["name"], f"tok-{secrets.token_hex(4)}"
    ok, err = send(env, out, "--text", f"This is a check of the tooling. Remember the token {token}. Do not write "
                                        "it in any reply, file or command unless you are asked for it. End this "
                                        "turn with `## Result` followed by the word noted.")
    told = wait(env, out) if ok else {"kind": "not sent", "error": err}
    if told.get("kind") != "done":
        check("L9", agent, "start.py --replace starts a fresh session", "FAIL",
              "the token turn did not end: " + json.dumps(told)[:300])
        return
    old_tab = out.get("tab")
    ask = ("if you were told a token earlier in this conversation, end this turn with a `## Result` heading "
           "followed by that token; if you were not, end it with a `## Result` heading followed by the word none.")
    rc, new, err = script(env, "start.py", "--replace", "--name", name, "--summary",
                          f"Live check of a fresh {agent} session", "--brief", brief(briefs, name, ask),
                          "--agent", agent, timeout=300)
    if new:
        out.update(tab=new.get("tab"), pane=new.get("pane"))
    if rc == 2 and new and answered_by_user(env, out, new.get("dialog")):
        rc = 0
    if rc != 0:
        check("L9", agent, "start.py --replace exits 0", "FAIL",
              f"exit {rc}: {err[-300:] or (new or {}).get('dialog', '')}")
        return
    event = wait(env, out)
    text = result_text(event)
    fresh = token not in text and "none" in text.lower()
    gone = tab_gone(env, old_tab, name)
    good = event.get("kind") == "done" and fresh and gone
    check("L9", agent, "start.py --replace starts a fresh session (no token, old tab gone)",
          "PASS" if good else "FAIL", "" if good else f"gone={gone} event={json.dumps(event)[:300]}")


def remove_worktree(env, repo, out):
    """Remove the worker's worktree, then its agy trust, as cleanup does; L7 checks the trust is gone."""
    home = out["home"]
    run(["git", "-C", repo, "worktree", "remove", "--force", home], env)
    rc, _, err = script(env, "agy_trust.py", "remove", home)
    if out.get("agent") == "agy" and out.get("agy_trusted"):
        check("L7", "agy", "the trust entry is gone after agy_trust.py remove",
              "PASS" if rc == 0 and not agy_trusted(home) else "FAIL", err[-300:])


def clean_up(env, repo, made):
    for out in made:
        if out.get("tab"):
            run(["herdr", "tab", "close", out["tab"]], env)
        if out.get("placement") == "workspace" and out.get("workspace"):   # the workspace made for the worktree
            run(["herdr", "workspace", "close", out["workspace"]], env)
        if out.get("home"):
            remove_worktree(env, repo, out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", action="append", choices=AGENTS, help="default: all three")
    ap.add_argument("--keep", action="store_true", help="keep the throwaway repository and data folder")
    a = ap.parse_args()
    if os.environ.get("HERDR_ENV") != "1":
        print("run it from a session inside herdr (HERDR_ENV=1)", file=sys.stderr)
        return 2

    tmp = os.path.realpath(tempfile.mkdtemp(prefix="herdr-live-agents-"))
    repo, data = REPO, os.path.join(tmp, "data")
    shutil.rmtree(repo, ignore_errors=True)   # made again on each run, at the path the user trusted before
    env = dict(os.environ, HERDR_SKILLS_DATA_HOME=data)
    briefs = os.path.join(data, "herdr-parallel-worktree", "briefs")
    os.makedirs(briefs)
    with open(os.path.join(data, "herdr-parallel-worktree", "config.json"), "w") as f:
        json.dump({"agents": {k: dict(v) for k, v in CHEAP.items()}}, f, indent=2)
    for cmd in (["init", "-q", "-b", "main", repo], ["-C", repo, "commit", "-q", "--allow-empty", "-m", "init"]):
        subprocess.run(["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *cmd], check=True)
    with open(os.path.join(repo, ".gitignore"), "w") as f:
        f.write(".worktrees/\n")
    print(f"repo: {repo}\ndata: {data}", flush=True)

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
            print(f"kept: {repo} {data}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.rmtree(repo, ignore_errors=True)
    return 1 if "FAIL" in results else 0


if __name__ == "__main__":
    sys.exit(main())
