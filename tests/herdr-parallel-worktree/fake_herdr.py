#!/usr/bin/env python3
"""A stand-in for the herdr CLI in unit tests.

Records every call and answers, in the shapes herdr prints, `workspace get`, `workspace list`, `worktree
list` (the space herdr knows for the repository), `worktree open` (idempotent, like herdr's `already_open`) and
`workspace close`. It plays through the skill's worker start (`worktree create` makes a real git worktree,
`plugin log list` (no plugins), `tab create`, `tab list`, `pane list`, `pane process-info`, `pane run`, `agent start`, `agent wait`,
`agent read`, ...) without running any agent. Anything else is recorded
and fails, which is enough to see that it was attempted.

  FAKE_HERDR_DIR       directory for calls.jsonl (one JSON array of arguments per call) and state.json
  FAKE_HERDR_REPO_KEY  the repo_key `workspace get` reports for any workspace, and `worktree list` for the repository
  FAKE_HERDR_SOURCE_WS the space `worktree list` says herdr knows for the repository (unset: none)
  FAKE_HERDR_REPO      the repository `worktree create` uses when called without --cwd (e.g. with --workspace)
  FAKE_HERDR_AGENT_START  how `agent start` answers: unset `working`; `idle`, `done` or `blocked` as its status;
                       `refused`, `timeout`, `agent_name_not_found`, `agent_not_ready` or `agent_pane_busy` as herdr's error code
  FAKE_HERDR_PANE_STATUS  the status of a started agent in `pane get`; empty means only a shell remains
  FAKE_HERDR_AGENT_STATUS the agent_status `agent get` reports (default idle)
  FAKE_HERDR_PROMPT    set to a herdr error code (agent_blocked, ...) for `agent prompt` to answer with
  FAKE_HERDR_SCREEN    a file whose text `pane read` prints (a dialog screen from fixtures/screens/)
  FAKE_HERDR_RENAME    set to a herdr error code for `agent rename` to answer with
  FAKE_HERDR_AGENT_START_SLEEP  seconds `agent start` sleeps before it answers
  FAKE_HERDR_FOCUSED   set to 1 for `pane get` to report the pane as focused (the user is viewing it)
  FAKE_HERDR_AGENT_GET set to a herdr error code (agent_not_found, ...) for `agent get` to answer with
  FAKE_HERDR_STARTED_ONLY  set: `agent get` knows only the names `agent start` started (agent_not_found otherwise)
  FAKE_HERDR_AGENTS    a JSON list of agents ({name?, agent, agent_status, cwd, agent_session}): `agent list` lists
                       them and `agent get` finds one by name (agent_not_found otherwise)
  FAKE_HERDR_SESSION_START  a session id: `agent start` runs the skill's entry.py session-start hook for the
                       agent, as the agent's own SessionStart hook would (HERDR_PW_WORKER = the agent's name)
  FAKE_HERDR_TURN_END  simulate a declaration at startup and after a prompt
  FAKE_HERDR_WAIT_TURN_END  simulate a declaration when agent wait settles
  FAKE_HERDR_TURN_KIND  declaration kind (default result)
Install it as `herdr` on PATH with fake_herdr.install(bin_dir).
"""
import json
import os
import subprocess
import sys
import time
from itertools import pairwise

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_herdr_locations import (
    answer_locations,
    next_workspace,
    tab_closed,
    workspace_closed,
)
from fake_herdr_state import (  # noqa: E402
    agent_get_error,
    answer_tabs,
    made_worktrees,
    remember_tab,
    tab_listing,
)
from skill_paths import SKILL_DIR  # noqa: E402


def install(bin_dir):
    """Write a `herdr` shim into bin_dir that runs this file; return bin_dir."""
    os.makedirs(bin_dir, exist_ok=True)
    shim = os.path.join(bin_dir, "herdr")
    with open(shim, "w") as f:
        f.write(f'#!/bin/sh\nexec "{sys.executable}" "{os.path.abspath(__file__)}" "$@"\n')
    os.chmod(shim, 0o755)
    return bin_dir


def calls(fake_dir):
    path = os.path.join(fake_dir, "calls.jsonl")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def report_hook(agent, name, pane, arg, event):
    """Run the skill's entry.py hook as the worker's agent would."""
    report = os.path.join(SKILL_DIR, "scripts", "hooks", "entry.py")
    subprocess.run([sys.executable, "-S", report, "--agent", agent, arg], input=json.dumps(event), text=True,
                   env=dict(os.environ, HERDR_ENV="1", HERDR_PANE_ID=pane, HERDR_PW_WORKER=name,
                            HERDR_PW_AGENT=agent), check=False)


TURN_ENDS = {"prompt": "FAKE_HERDR_TURN_END", "wait": "FAKE_HERDR_WAIT_TURN_END"}


def turn_end(state, save, pane, var="FAKE_HERDR_TURN_END"):
    if os.environ.get(var) is None:
        return
    entry = state.setdefault("panes", {}).setdefault(pane, {})
    entry["agent_status"] = "idle"
    values = entry.setdefault("tokens", {})
    seq = str(time.monotonic_ns() // 1000)
    values[f"hpw_{seq}_kind"] = os.environ.get("FAKE_HERDR_TURN_KIND", "result")
    values[f"hpw_{seq}_seq"] = seq
    save()


def report_metadata(state, args):
    pane = state.setdefault("panes", {}).setdefault(args[2], {})
    tokens = pane.setdefault("tokens", {})
    for flag, value in pairwise(args):
        if flag == "--token":
            key, _, text = value.partition("=")
            tokens[key] = text
        elif flag == "--clear-token":
            tokens.pop(value, None)
        elif flag == "--state-label":
            key, _, text = value.partition("=")
            pane.setdefault("state_labels", {})[key] = text
    if "--clear-state-labels" in args:
        pane.pop("state_labels", None)


def start_agent(name, opt, state, state_path, save, reply):
    if os.environ.get("FAKE_HERDR_AGENT_START_SLEEP"):
        time.sleep(float(os.environ["FAKE_HERDR_AGENT_START_SLEEP"]))
    how = os.environ.get("FAKE_HERDR_AGENT_START", "working")
    if how in ("refused", "agent_pane_busy"):
        reply({"error": {"code": how, "message": f"fake herdr: {how}"}}, 1)
    pane = opt("--pane")
    if os.environ.get("FAKE_HERDR_PANE_STATUS") != "":
        state.setdefault("started_panes", {})[name] = pane
        state.setdefault("panes", {}).setdefault(pane, {})["agent"] = opt("--kind")
    save()
    if session := os.environ.get("FAKE_HERDR_SESSION_START"):
        report_hook(opt("--kind"), name, opt("--pane"), "session-start", {"session_id": session})
    if os.environ.get("FAKE_HERDR_TURN_END") is not None:
        if os.path.exists(state_path):
            with open(state_path) as f:
                state.update(json.load(f))
        turn_end(state, save, opt("--pane"))
    if how in ("timeout", "agent_name_not_found", "agent_not_ready"):
        reply({"error": {"code": how, "message": f"fake herdr: {how}"}}, 1)
    reply({"result": {"type": "agent_started", "status": how}})


def main():
    d = os.environ["FAKE_HERDR_DIR"]
    args = sys.argv[1:]
    with open(os.path.join(d, "calls.jsonl"), "a") as f:
        f.write(json.dumps(args) + "\n")
    state_path = os.path.join(d, "state.json")
    state = {"workspaces": []}
    if os.path.exists(state_path):
        with open(state_path) as f:
            state = json.load(f)

    def save():
        with open(state_path, "w") as f:
            json.dump(state, f)

    def opt(name):
        return args[args.index(name) + 1] if name in args[:-1] else None

    def reply(obj, code=0):
        print(json.dumps(obj))
        sys.exit(code)

    if args[:2] == ["integration", "status"]:
        print(os.environ.get("FAKE_HERDR_INTEGRATION", ""))
        return
    if args[:2] == ["pane", "report-metadata"]:
        if not {"--token", "--clear-token", "--state-label", "--clear-state-labels"}.intersection(args[3:]):
            print("missing metadata field to set or clear", file=sys.stderr)
            sys.exit(2)
        pane_id = args[2]
        if tab_closed(state, pane_id.replace(":p", ":t")):
            error = {"code": "pane_not_found", "message": f"pane {pane_id} not found"}
            print(json.dumps({"error": error, "id": "cli:request"}, separators=(",", ":")), file=sys.stderr)
            sys.exit(1)
        report_metadata(state, args)
        save()
        return
    answer_locations(args, state, opt, save, reply)
    if args[:2] == ["worktree", "list"]:
        key = os.environ.get("FAKE_HERDR_REPO_KEY", "")
        src = {"repo_key": key, "repo_name": os.path.basename(os.path.dirname(key)), "repo_root": opt("--cwd")}
        if os.environ.get("FAKE_HERDR_SOURCE_WS"):
            src["source_workspace_id"] = os.environ["FAKE_HERDR_SOURCE_WS"]
        reply({"result": {"source": src, "worktrees": made_worktrees(state)}})
    # The skill's worker start (steps 1-5). The worktree is a real one, so `git -C <worktree>` works afterwards;
    # no agent runs: every worker "finishes" at once with an empty result.
    if args[:2] == ["worktree", "create"]:
        if message := os.environ.get("FAKE_HERDR_CREATE_ERROR"):
            reply({"error": {"code": "git_failed", "message": message}}, 1)
        repo = opt("--cwd") or os.environ.get("FAKE_HERDR_REPO") or os.getcwd()
        branch = opt("--branch") or f"fake-{len(state['workspaces']) + 1}"
        path = opt("--path") or os.path.join(d, "worktrees", branch.replace("/", "-"))
        add = ["-b", branch, path, opt("--base")] if opt("--base") else [path, branch]
        r = subprocess.run(["git", "-C", repo, "worktree", "add", "-q", *add], capture_output=True, text=True, check=False)
        if r.returncode != 0:
            reply({"error": {"code": "git_failed", "message": r.stderr.strip()}}, 1)
        wid = next_workspace(state)
        w = {"workspace_id": wid, "label": opt("--label") or branch, "worktree": {"checkout_path": path}}
        state["workspaces"].append(w)
        save()
        reply({"result": {"worktree": {"path": path, "branch": branch}, "workspace": w,
                          "root_pane": {"pane_id": f"{wid}:p1"}}})
    if args[:3] == ["plugin", "log", "list"]:
        reply({"result": {"logs": []}})                      # no plugins react to the fake worktrees
    if args[:2] == ["tab", "create"]:
        wid = opt("--workspace") or "wf0"
        if workspace_closed(state, wid):
            reply({"error": {"code": "workspace_not_found"}}, 1)
        n = state.setdefault("tabs", 0) + 1
        state["tabs"] = n
        remember_tab(state, f"{wid}:t{n + 1}", opt("--label"), opt("--cwd"))
        save()
        reply({"result": {"tab": {"tab_id": f"{wid}:t{n + 1}"}, "root_pane": {"pane_id": f"{wid}:p{n + 1}"}}})
    answer_tabs(args, state, save, reply)
    if args[:2] == ["agent", "rename"] and os.environ.get("FAKE_HERDR_RENAME"):
        reply({"error": {"code": os.environ["FAKE_HERDR_RENAME"], "message": "fake herdr"}}, 1)
    if args[:2] in (["pane", "run"], ["agent", "rename"], ["pane", "wait-output"], ["tab", "close"]):
        reply({"result": {"type": "ok"}})
    if args[:2] == ["pane", "read"]:   # herdr prints the screen as plain text, not JSON
        if os.environ.get("FAKE_HERDR_SCREEN"):
            with open(os.environ["FAKE_HERDR_SCREEN"], encoding="utf-8") as f:
                print(f.read())
            sys.exit(0)
        print("Commit your work. Do not push or open a pull request.\n$ ")
        sys.exit(0)
    if args[:2] == ["agent", "start"]:
        start_agent(args[2], opt, state, state_path, save, reply)
    if args[:2] == ["agent", "list"] and os.environ.get("FAKE_HERDR_AGENT_GET") == "agent_not_found":
        reply({"result": {"agents": []}})
    if args[:2] in (["agent", "list"], ["agent", "get"]) and os.environ.get("FAKE_HERDR_AGENTS") is not None:
        agents = json.loads(os.environ["FAKE_HERDR_AGENTS"])
        if args[1] == "list":
            reply({"result": {"agents": agents}})
        hit = next((a for a in agents if len(args) > 2 and a.get("name") == args[2]), None)
        if hit is None:
            reply({"error": {"code": "agent_not_found", "message": "fake herdr"}}, 1)
        reply({"result": {"agent": hit}})
    if args[:2] == ["agent", "get"] and len(args) > 2:
        if code := agent_get_error(args, state):
            reply({"error": {"code": code, "message": "fake herdr"}}, 1)
        pane = state.get("started_panes", {}).get(args[2], "wf1:p1")
        info = next((p for p in tab_listing(["pane", "list"], state)["panes"] if p["pane_id"] == pane), {})
        reply({"result": {"agent": {"name": args[2], "agent_status": os.environ.get("FAKE_HERDR_AGENT_STATUS", "idle"),
                                    "tab_id": pane.replace(":p", ":t"), "pane_id": pane, **info}}})
    if args[:2] == ["agent", "prompt"] and os.environ.get("FAKE_HERDR_PROMPT"):
        reply({"error": {"code": os.environ["FAKE_HERDR_PROMPT"], "message": "fake herdr"}}, 1)
    if args[:2] in (["agent", "prompt"], ["agent", "wait"]):   # the turn sent, or the one waited for, ends
        turn_end(state, save, state.get("started_panes", {}).get(args[2], "wf1:p1"), TURN_ENDS[args[1]])
        reply({"result": {"type": "ok"} if args[1] == "prompt" else {"status": "done"}})
    if args[:2] == ["agent", "read"]:
        reply({"result": {"text": "## Result\nFake worker for a test run: nothing was changed."}})
    reply({"error": {"code": "not_supported", "message": "fake herdr: this command is not simulated"}}, 1)


if __name__ == "__main__":
    main()
