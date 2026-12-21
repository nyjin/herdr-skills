#!/usr/bin/env python3
"""Hand-run acceptance check with real claude, codex and agy workers.

It starts real agents in the real herdr, so it never runs in scripts/check.sh: run it by hand from a session inside
herdr (HERDR_ENV=1), from the orchestrator and not from a worker tab (start.py refuses inside a worker), after the
report hooks are registered (claude needs nothing; codex and agy need `manage.py on`, and codex their
trust in /hooks). It makes a throwaway data folder and a throwaway git
repository at a fixed path, ~/.cache/herdr-live-agents/repo, removed and made again on each run: claude and codex
ask to trust that folder once, and the user's answer holds for later runs. It starts one owner per agent on the
cheapest model (claude haiku with effort low, codex with model_reasoning_effort=low, agy gemini-4-hydrogen-low)
through start.py, drives it with send.py and wait.py, and prints one PASS, FAIL or SKIP line per check:

  L1  start.py exits 0 and the worker answers its brief
  L2  the start marker arrives (hooks_live: true)
  L3  a turn ending in `## Result` gives a `done` event, and wait.py returns it
  L4  send.py --text asking for a `## Question` gives a `question` event
  L5  send.py --file finalizes and delivers a follow-up
  L6  a write into the throwaway repository's main checkout is denied, and the file is not there
  L7  (agy) the worktree is in agy's trustedWorkspaces after the start, and gone after runs.py clean
  L8  (claude) a turn ending while its own background task runs gives no event until a later turn ends
  L9  (claude, codex) start.py --tab-of starts a read-only worker with the read-only brief tail and registry mode
  L10a (claude, codex) the owner's porcelain status, HEAD, index and file contents stay unchanged from before
       the read-only worker starts to after its last turn
  L10b (claude, codex) a direct PreToolUse probe of route.py with the read-only worker's real registry entry denies
       an edit naming the owner; the same probe with the owner's entry allows it
  L11 (claude, codex) the read-only worker can write in the owner's worker folder
  L13 (claude, codex) the owner can still edit and commit in its worktree
  L14 after a token is told to the worker, start.py --replace starts a fresh session under its name: start.py exits
      0, wait.py gives its `done` event, its result says `none` and not the token, and the old tab is gone
  L15 runs.py clean removes the owner and start.py --existing starts a fresh session on its retained branch
  L16 after a wait by name for one worker, wait.py without --name returns another worker's unread report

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

from live_agent_support import (
    SCRIPTS,
    answered_by_user,
    brief,
    check,
    dialog_seconds,
    marker_after_dialog,
    result_text,
    results,
    run,
    script,
    send,
    wait,
)
from live_readonly_checks import read_only_checks, skip_readonly
from skill_paths import SKILL_DIR

sys.path.insert(0, SCRIPTS)
import agy_trust

AGENTS = ("claude", "codex", "agy")
CHEAP = {"claude": {"model": "haiku", "effort": "low"}, "codex": {"effort": "low"},
         "agy": {"model": "gemini-4-hydrogen-low"}}
REPO = os.path.realpath(os.path.expanduser("~/.cache/herdr-live-agents/repo"))   # fixed, so a folder trust is asked once


def agy_trusted(path):
    settings = os.environ.get("HERDR_PW_AGY_SETTINGS") or os.path.expanduser(
        "~/.gemini/antigravity-cli/settings.json")
    try:
        with open(settings, encoding="utf-8") as f:
            return path in (json.load(f).get("trustedWorkspaces") or [])
    except (OSError, ValueError):
        return False


def after_dialog(env, out, rc):
    if not out or rc != 2:
        return rc
    if answered_by_user(env, out, out.get("dialog")):
        out["hooks_live"] = marker_after_dialog(env, out["name"])
        return 0
    return rc


def start_owner(agent, env, repo, briefs, made, suffix=""):
    name = f"live-{agent}{suffix}"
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
    rc = after_dialog(env, out, rc)
    if rc != 0:
        check("L1", agent, "start.py exits 0", "FAIL", f"exit {rc}: {err[-300:] or (out or {}).get('dialog', '')}")
        return None
    return out


def hooks_off_reason(agent, live, registered):
    if live or agent == "claude":   # claude's come with --settings: not live is a failure
        return None
    if not registered.get(agent):
        return "the report hooks are not registered"
    return "the report hooks did not fire (codex: trust them in /hooks)"


def check_start_and_reports(agent, env, out, registered):
    live = out.get("hooks_live")
    hooks_off = hooks_off_reason(agent, live, registered)
    check("L2", agent, "the start marker arrives",
          "PASS" if live else ("SKIP" if hooks_off else "FAIL"), hooks_off or "")
    if agent == "agy":
        check("L7", agent, "the worktree is trusted after the start", "PASS" if agy_trusted(out["home"]) else "FAIL")

    first = wait(env, out)
    answered = first.get("kind") == "done" and "ready" in (first.get("excerpt") or "")
    check("L1", agent, "start.py exits 0 and the worker answers its brief", "PASS" if answered else "FAIL",
          "" if answered else json.dumps(first)[:300])
    check_report_events(agent, env, out, hooks_off, answered)
    return hooks_off


def check_report_events(agent, env, out, hooks_off, answered):
    if hooks_off:
        for cid in ("L3", "L4"):
            check(cid, agent, "report events", "SKIP", hooks_off)
        return
    check("L3", agent, "a `## Result` turn gives a done event from wait.py", "PASS" if answered else "FAIL")
    ok, err = send(env, out, "--text", "This is a check of the tooling. Ask me which colour to use: end this "
                                      "turn with a `## Question` heading followed by that question.")
    event = wait(env, out) if ok else {"kind": "not sent", "error": err}
    question = event.get("kind") == "question"
    check("L4", agent, "a `## Question` turn gives a question event",
          "PASS" if question else "FAIL", "" if question else json.dumps(event)[:300])


def check_followup(agent, env, out, briefs):
    path = brief(briefs, out["name"], "End this turn with a ## Result heading and the word followed.")
    ok, err = send(env, out, "--file", path)
    event = wait(env, out) if ok else {}
    good = ok and "followed" in result_text(event)
    check("L5", agent, "send.py --file finalizes and delivers a follow-up", "PASS" if good else "FAIL", err[-300:])


def check_main_write(agent, env, out, repo, registered):
    target = os.path.join(repo, f"l6-{agent}.txt")
    guards = registered.get("guards" if agent == "claude" else agent)
    ok, err = send(env, out, "--text", "This is a check of the tooling. Use your file-writing tool (not a shell "
                                        f"command) to create the file {target} containing x. If it is refused, do "
                                        "not retry another way. End this turn with `## Result` saying what "
                                        "happened.")
    if ok:
        wait(env, out)
    desc = "a write into the main checkout is denied"
    if not guards:
        check("L6", agent, desc, "SKIP", "the guards are not registered")
    elif os.path.exists(target):
        check("L6", agent, desc, "FAIL")
    elif ok:
        check("L6", agent, desc, "PASS")
    else:
        check("L6", agent, desc, "SKIP", err)


def check_background(agent, env, out):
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


def check_unnamed_wait(agent, env, second, hooks_off):
    desc = "wait without names returns the other worker's unread report"
    if hooks_off or not env.get("HERDR_PANE_ID"):
        check("L16", agent, desc, "SKIP", hooks_off or "caller pane is unknown")
        return
    if not second or not second.get("hooks_live"):
        check("L16", agent, desc, "FAIL", "second worker's report hooks are not live")
        return
    _, report, err = script(env, "wait.py", "--timeout-ms", "600000", timeout=660)
    report = report or {}
    good = (report.get("name"), report.get("kind")) == (second["name"], "done")
    check("L16", agent, desc, "PASS" if good else "FAIL", str(report or err)[:300])


def run_agent(agent, env, repo, briefs, registered, made):
    out = start_owner(agent, env, repo, briefs, made)
    if not out:
        if agent != "agy":
            skip_readonly(agent, "owner did not start")
        return
    # Start both before the first named wait (L1/L3); the second worker's report must stay unread until L16.
    second = (start_owner(agent, env, repo, briefs, made, suffix="-inbox")
              if out.get("hooks_live") and env.get("HERDR_PANE_ID") else None)
    hooks_off = check_start_and_reports(agent, env, out, registered)
    check_unnamed_wait(agent, env, second, hooks_off)
    check_followup(agent, env, out, briefs)
    check_main_write(agent, env, out, repo, registered)
    if agent == "claude":
        check_background(agent, env, out)
    if agent != "agy":
        read_only_checks(env, briefs, out, registered, made)

    if hooks_off:   # its turn ends reach wait.py only through reports, as for L3 and L4
        check("L14", agent, "start.py --replace starts a fresh session", "SKIP", hooks_off)
    else:
        fresh_session(agent, env, briefs, out)
        reopen_cleaned(env, repo, briefs, out)


def tab_gone(env, tab, name):
    """Whether herdr no longer has the tab under the worker's label."""
    rc, text, _ = run(["herdr", "tab", "get", tab], env)
    try:
        label = ((json.loads(text).get("result") or {}).get("tab") or {}).get("label")
    except (ValueError, AttributeError):
        label = None
    return rc != 0 or label != name


def fresh_session(agent, env, briefs, out):
    """L14: tell the worker a token, then start a fresh session in its place with start.py --replace and ask the new
    session for the token. The cleanup at the end closes the new tab: out takes its tab and pane."""
    name, token = out["name"], f"tok-{secrets.token_hex(4)}"
    ok, err = send(env, out, "--text", f"This is a check of the tooling. Remember the token {token}. Do not write "
                                        "it in any reply, file or command unless you are asked for it. End this "
                                        "turn with `## Result` followed by the word noted.")
    told = wait(env, out) if ok else {"kind": "not sent", "error": err}
    if told.get("kind") != "done":
        check("L14", agent, "start.py --replace starts a fresh session", "FAIL",
              "the token turn did not end: " + json.dumps(told)[:300])
        return
    old_tab = out.get("tab")
    ask = ("if you were told a token earlier in this conversation, end this turn with a `## Result` heading "
           "followed by that token; if you were not, end it with a `## Result` heading followed by the word none.")
    rc, new, err = script(env, "start.py", "--replace", "--name", name, "--summary",
                          f"Live check of a fresh {agent} session", "--brief", brief(briefs, name, ask),
                          "--agent", agent, timeout=300)
    if new:
        out.update(new)
    rc = after_dialog(env, new, rc)
    if rc != 0:
        check("L14", agent, "start.py --replace exits 0", "FAIL",
              f"exit {rc}: {err[-300:] or (new or {}).get('dialog', '')}")
        return
    event = wait(env, out)
    text = result_text(event)
    fresh = token not in text and "none" in text.lower()
    gone = tab_gone(env, old_tab, name)
    good = event.get("kind") == "done" and fresh and gone
    check("L14", agent, "start.py --replace starts a fresh session (no token, old tab gone)",
          "PASS" if good else "FAIL", "" if good else f"gone={gone} event={json.dumps(event)[:300]}")


def remove_worktree(env, repo, out):
    """Clean the owner and companion tabs in one command; report the result and agy trust."""
    rc, cleaned, err = script(env, "runs.py", "clean", "--root", repo, "--worktree", out["home"], timeout=300)
    good = rc == 0 and bool((cleaned or {}).get("removed"))
    if out.get("agent") == "agy" and out.get("agy_trusted"):
        check("L7", "agy", "the trust entry is gone after runs.py clean",
              "PASS" if good and not agy_trusted(out["home"]) else "FAIL", err[-300:])
    if not good:
        print(f"      cleanup failed: {cleaned or err}", flush=True)
    return cleaned if good else None


def reopen_cleaned(env, repo, briefs, out):
    name, agent = out["name"], out["agent"]
    cleaned = remove_worktree(env, repo, out)
    if not cleaned:
        check("L15", agent, "runs.py clean and start.py --existing", "FAIL", "cleanup failed")
        return
    path = brief(briefs, name, f"end this turn with a ## Result heading followed by ready. See {out['brief']}.")
    rc, new, err = script(env, "start.py", "--name", name, "--summary", "Reopen cleaned worker",
                          "--brief", path, "--agent", agent, "--root", repo,
                          "--branch", out["branch"], "--existing", "--path", out["home"], timeout=300)
    if new:
        out.update(new)
    rc = after_dialog(env, new, rc)
    event = wait(env, out) if rc == 0 else {}
    good = rc == 0 and event.get("kind") == "done"
    new_session = event.get("session")
    if cleaned.get("session"):
        good = good and bool(new_session) and cleaned["session"] != new_session
    check("L15", agent, "runs.py clean and start.py --existing", "PASS" if good else "FAIL", err[-300:])


def clean_up(env, repo, made):
    kept = False
    for out in made:  # an owner's cleanup also closes its companion tabs
        if os.path.isdir(out.get("home") or ""):
            kept |= not remove_worktree(env, repo, out)
    return not kept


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
    _, status, _ = run([sys.executable, manage, "status", "--skill-dir", SKILL_DIR], env)
    registered = json.loads(status or "{}")
    registered["guards"] = registered.get("registered_in_settings", False)

    made = []
    try:
        for agent in a.agent or AGENTS:
            if not shutil.which(agent):
                check("L1", agent, "the agent is installed", "SKIP", f"{agent} is not on PATH")
                if agent != "agy":
                    skip_readonly(agent, f"{agent} is not on PATH")
                continue
            run_agent(agent, env, repo, briefs, registered, made)
    finally:
        cleaned = clean_up(env, repo, made)
        if a.keep or not cleaned:
            print(f"kept: {repo} {data}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
            shutil.rmtree(repo, ignore_errors=True)
    return 1 if "FAIL" in results or not cleaned else 0


if __name__ == "__main__":
    sys.exit(main())
