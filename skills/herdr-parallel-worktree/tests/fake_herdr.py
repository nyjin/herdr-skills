#!/usr/bin/env python3
"""A stand-in for the herdr CLI in live tests, so a real `claude -p` run never touches the user's herdr.

Records every call and answers, in the shapes herdr prints, `workspace get`, `workspace list`, `worktree
list` (the space herdr knows for the repository), `worktree open` (idempotent, like herdr's `already_open`) and
`workspace close`. The hooks call no herdr command; it plays through the skill's worker start (`worktree create` makes a real git worktree,
`plugin log list` (no plugins), `tab create`, `tab list`, `pane list`, `pane process-info`, `pane run`, `agent start`, `agent wait`,
`agent read`, ...) without running any agent. Anything else is recorded
and fails, which is enough to see that it was attempted.

  FAKE_HERDR_DIR       directory for calls.jsonl (one JSON array of arguments per call) and state.json
  FAKE_HERDR_REPO_KEY  the repo_key `workspace get` reports for any workspace, and `worktree list` for the repository
  FAKE_HERDR_SOURCE_WS the space `worktree list` says herdr knows for the repository (unset: none)
  FAKE_HERDR_REPO      the repository `worktree create` uses when called without --cwd (e.g. with --workspace)
  FAKE_HERDR_AGENT_START  how `agent start` answers: unset `working`; `idle`, `done` or `blocked` as its status;
                       `timeout`, `agent_not_ready` or `agent_pane_busy` as herdr's error code
  FAKE_HERDR_PANE_STATUS  the agent_status `pane get` reports (default working)
  FAKE_HERDR_AGENT_STATUS the agent_status `agent get` reports (default idle)
  FAKE_HERDR_PROMPT    set to a herdr error code (agent_blocked, ...) for `agent prompt` to answer with
  FAKE_HERDR_SCREEN    a file whose text `pane read` prints (a dialog screen from tests/fixtures/screens/)
  FAKE_HERDR_RENAME    set to a herdr error code for `agent rename` to answer with
  FAKE_HERDR_AGENT_START_SLEEP  seconds `agent start` sleeps before it answers
  FAKE_HERDR_FOCUSED   set to 1 for `pane get` to report the pane as focused (the user is viewing it)
  FAKE_HERDR_AGENT_GET set to a herdr error code (agent_not_found, ...) for `agent get` to answer with
  FAKE_HERDR_STARTED_ONLY  set: `agent get` knows only the names `agent start` started (agent_not_found otherwise)
  FAKE_HERDR_AGENTS    a JSON list of agents ({name?, agent, agent_status, cwd, agent_session}): `agent list` lists
                       them and `agent get` finds one by name (agent_not_found otherwise)
  FAKE_HERDR_SESSION_START  a session id: `agent start` runs the skill's report.py session-start hook for the
                       agent, as the agent's own SessionStart hook would (HERDR_PW_WORKER = the agent's name)
  FAKE_HERDR_TURN_END  a reply: `agent prompt` (and `agent start`) runs the skill's report.py stop hook with it as the
                       turn's last message, in that session, as the agent's Stop hook would at its turn's end
  FAKE_HERDR_WAIT_TURN_END  a reply: `agent wait` reports it the same way, as the end of the turn it waited for

Install it as `herdr` on PATH with fake_herdr.install(bin_dir).
"""
import json
import os
import subprocess
import sys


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


def report_hook(agent, name, arg, event):
    """Run the skill's report.py hook as the worker's agent would."""
    report = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "hooks", "report.py")
    subprocess.run([sys.executable, "-S", report, "--agent", agent, arg], input=json.dumps(event), text=True,
                   env=dict(os.environ, HERDR_PW_WORKER=name))


def recorded_agent(name):
    """The worker's agent as the skill recorded it in agents.json (claude when it is not there)."""
    path = os.path.join(os.environ.get("HERDR_SKILLS_DATA_HOME", ""), "herdr-parallel-worktree", "agents.json")
    try:
        with open(path) as f:
            return json.load(f)[name]["agent"]
    except (OSError, ValueError, KeyError):
        return "claude"


TURN_ENDS = {"prompt": "FAKE_HERDR_TURN_END", "wait": "FAKE_HERDR_WAIT_TURN_END"}


def turn_end(agent, name, var="FAKE_HERDR_TURN_END"):
    if os.environ.get(var) is not None:
        report_hook(agent, name, "stop", {"session_id": os.environ.get("FAKE_HERDR_SESSION_START"),
                                          "last_assistant_message": os.environ[var]})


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

    if args[:2] == ["workspace", "get"] and len(args) > 2:
        reply({"result": {"workspace": {"workspace_id": args[2],
                                        "worktree": {"repo_key": os.environ.get("FAKE_HERDR_REPO_KEY", "")}}}})
    if args[:2] == ["worktree", "list"]:
        key = os.environ.get("FAKE_HERDR_REPO_KEY", "")
        src = {"repo_key": key, "repo_name": os.path.basename(os.path.dirname(key)), "repo_root": opt("--cwd")}
        if os.environ.get("FAKE_HERDR_SOURCE_WS"):
            src["source_workspace_id"] = os.environ["FAKE_HERDR_SOURCE_WS"]
        made = [{"path": w["worktree"]["checkout_path"], "is_linked_worktree": True,
                 "open_workspace_id": w["workspace_id"]} for w in state["workspaces"] if w.get("worktree")]
        reply({"result": {"source": src, "worktrees": made}})
    if args[:2] == ["tab", "get"] and len(args) > 2:
        reply({"result": {"tab": {"tab_id": args[2], "agent_status": "idle", "focused": False,
                                  "label": state.get("labels", {}).get(args[2])}}})
    if args[:2] == ["workspace", "list"]:
        reply({"result": {"workspaces": state["workspaces"]}})
    if args[:2] == ["worktree", "open"]:
        path = opt("--path")
        for w in state["workspaces"]:
            if w["worktree"]["checkout_path"] == path:
                reply({"result": {"already_open": True, "workspace": w}})
        w = {"workspace_id": f"wf{len(state['workspaces']) + 1}", "label": opt("--label"),
             "worktree": {"checkout_path": path}}
        state["workspaces"].append(w)
        save()
        reply({"result": {"already_open": False, "workspace": w}})
    if args[:2] == ["workspace", "close"] and len(args) > 2:
        state["workspaces"] = [w for w in state["workspaces"] if w["workspace_id"] != args[2]]
        save()
        reply({"result": {"type": "ok"}})

    # The skill's worker start (steps 1-5). The worktree is a real one, so `git -C <worktree>` works afterwards;
    # no agent runs: every worker "finishes" at once with an empty result.
    if args[:2] == ["worktree", "create"]:
        repo = opt("--cwd") or os.environ.get("FAKE_HERDR_REPO") or os.getcwd()
        branch = opt("--branch") or f"fake-{len(state['workspaces']) + 1}"
        path = opt("--path") or os.path.join(d, "worktrees", branch.replace("/", "-"))
        r = subprocess.run(["git", "-C", repo, "worktree", "add", "-q", "-b", branch, path, opt("--base") or "HEAD"],
                           capture_output=True, text=True)
        if r.returncode != 0:
            reply({"error": {"code": "git_failed", "message": r.stderr.strip()}}, 1)
        wid = f"wf{len(state['workspaces']) + 1}"
        w = {"workspace_id": wid, "label": opt("--label") or branch, "worktree": {"checkout_path": path}}
        state["workspaces"].append(w)
        save()
        reply({"result": {"worktree": {"path": path, "branch": branch}, "workspace": w,
                          "root_pane": {"pane_id": f"{wid}:p1"}}})
    if args[:3] == ["plugin", "log", "list"]:
        reply({"result": {"logs": []}})                      # no plugins react to the fake worktrees
    if args[:2] == ["tab", "create"]:
        wid = opt("--workspace") or "wf0"
        n = state.setdefault("tabs", 0) + 1
        state["tabs"] = n
        state.setdefault("labels", {})[f"{wid}:t{n + 1}"] = opt("--label")
        state.setdefault("cwds", {})[f"{wid}:t{n + 1}"] = opt("--cwd")
        save()
        reply({"result": {"tab": {"tab_id": f"{wid}:t{n + 1}"}, "root_pane": {"pane_id": f"{wid}:p{n + 1}"}}})
    if args[:2] == ["tab", "close"] and len(args) > 2:
        state.get("labels", {}).pop(args[2], None)
        state.get("cwds", {}).pop(args[2], None)
        save()
    if args[:2] == ["tab", "list"]:   # every tab `tab create` made and nothing closed
        reply({"result": {"tabs": [{"tab_id": t, "label": label} for t, label in state.get("labels", {}).items()]}})
    if args[:2] == ["pane", "list"]:
        reply({"result": {"panes": [{"pane_id": t.replace(":t", ":p"), "tab_id": t, "workspace_id": t.split(":")[0],
                                     "cwd": cwd} for t, cwd in state.get("cwds", {}).items()]}})
    if args[:2] == ["pane", "process-info"]:
        reply({"result": {"process_info": {"shell_pid": 1, "foreground_process_group_id": 1}}})
    if args[:2] == ["agent", "rename"] and os.environ.get("FAKE_HERDR_RENAME"):
        reply({"error": {"code": os.environ["FAKE_HERDR_RENAME"], "message": "fake herdr"}}, 1)
    if args[:2] in (["pane", "run"], ["agent", "rename"], ["pane", "wait-output"], ["tab", "close"]):
        reply({"result": {"type": "ok"}})
    if args[:2] == ["pane", "get"]:
        pane = args[2] if len(args) > 2 else ""
        reply({"result": {"pane": {"pane_id": pane, "tab_id": pane.replace(":p", ":t"),
                                   "workspace_id": pane.split(":")[0],
                                   "agent_status": os.environ.get("FAKE_HERDR_PANE_STATUS", "working"),
                                   "agent": "claude", "session_id": "fake-session",
                                   "focused": os.environ.get("FAKE_HERDR_FOCUSED") == "1"}}})
    if args[:2] == ["pane", "read"]:   # herdr prints the screen as plain text, not JSON
        if os.environ.get("FAKE_HERDR_SCREEN"):
            with open(os.environ["FAKE_HERDR_SCREEN"], encoding="utf-8") as f:
                print(f.read())
            sys.exit(0)
        print("Commit your work. Do not push or open a pull request.\n$ ")
        sys.exit(0)
    if args[:2] == ["agent", "start"]:
        state.setdefault("started", []).append(args[2])
        save()
        if os.environ.get("FAKE_HERDR_AGENT_START_SLEEP"):
            import time
            time.sleep(float(os.environ["FAKE_HERDR_AGENT_START_SLEEP"]))
        if os.environ.get("FAKE_HERDR_SESSION_START"):
            report_hook(opt("--kind"), args[2], "session-start", {"session_id": os.environ["FAKE_HERDR_SESSION_START"]})
        turn_end(opt("--kind"), args[2])
        how = os.environ.get("FAKE_HERDR_AGENT_START", "working")
        if how in ("timeout", "agent_not_ready", "agent_pane_busy"):
            reply({"error": {"code": how, "message": f"fake herdr: {how}"}}, 1)
        reply({"result": {"type": "agent_started", "status": how}})
    if args[:2] in (["agent", "list"], ["agent", "get"]) and os.environ.get("FAKE_HERDR_AGENTS") is not None:
        agents = json.loads(os.environ["FAKE_HERDR_AGENTS"])
        if args[1] == "list":
            reply({"result": {"agents": agents}})
        hit = next((a for a in agents if len(args) > 2 and a.get("name") == args[2]), None)
        if hit is None:
            reply({"error": {"code": "agent_not_found", "message": "fake herdr"}}, 1)
        reply({"result": {"agent": hit}})
    if args[:2] == ["agent", "get"] and len(args) > 2:
        if os.environ.get("FAKE_HERDR_STARTED_ONLY") and args[2] not in state.get("started", []):
            reply({"error": {"code": "agent_not_found", "message": "fake herdr"}}, 1)
        if os.environ.get("FAKE_HERDR_AGENT_GET"):
            reply({"error": {"code": os.environ["FAKE_HERDR_AGENT_GET"], "message": "fake herdr"}}, 1)
        reply({"result": {"agent": {"name": args[2], "agent_status": os.environ.get("FAKE_HERDR_AGENT_STATUS", "idle"),
                                    "tab_id": "wf1:t1", "pane_id": "wf1:p1"}}})
    if args[:2] == ["agent", "prompt"] and os.environ.get("FAKE_HERDR_PROMPT"):
        reply({"error": {"code": os.environ["FAKE_HERDR_PROMPT"], "message": "fake herdr"}}, 1)
    if args[:2] in (["agent", "prompt"], ["agent", "wait"]):   # the turn sent, or the one waited for, ends
        turn_end(recorded_agent(args[2]), args[2], TURN_ENDS[args[1]])
        reply({"result": {"type": "ok"} if args[1] == "prompt" else {"status": "done"}})
    if args[:2] == ["agent", "read"]:
        reply({"result": {"text": "## Result\nFake worker for a test run: nothing was changed."}})
    reply({"error": {"code": "not_supported", "message": "fake herdr: this command is not simulated"}}, 1)


if __name__ == "__main__":
    main()
