"""The answers fake_herdr.py takes from its state.json: the tabs `tab create` made, the names `agent start`
started and the worktrees `worktree create` made."""
import os

from fake_herdr_locations import close_tab, tab_closed


def worker_state(records):
    """Seed pane list, pane get and agent get from the same launch records."""
    panes = {r["pane_id"]: r for r in records}
    running = {r["name"]: r["pane_id"] for r in records if r.get("name") and r.get("agent")}
    return {"panes": panes, "started_panes": running, "started": list(running)}


def state_change(args, state):
    """`tab close` forgets the tab; `agent start` records its name for FAKE_HERDR_STARTED_ONLY. Whether it was one."""
    if args[:2] == ["tab", "close"] and len(args) > 2:
        close_tab(state, args[2])
        return True
    if args[:2] == ["agent", "start"]:
        result = os.environ.get("FAKE_HERDR_AGENT_START")
        if result in ("refused", "agent_pane_busy"):
            return False
        if result in ("timeout", "agent_name_not_found") and (os.environ.get("FAKE_HERDR_RENAME")
                                                            or os.environ.get("FAKE_HERDR_PANE_STATUS") == ""):
            return False
        state.setdefault("started", []).append(args[2])
        return True
    return False


def tab_listing(args, state):
    """`tab list` and `pane list` (open tabs and explicitly supplied panes); `pane process-info`, a shell at
    its prompt; None for any other command."""
    if args[:2] == ["tab", "list"]:
        return {"tabs": [{"tab_id": t, "label": label} for t, label in state.get("labels", {}).items()]}
    if args[:2] == ["pane", "list"]:
        panes = {t.replace(":t", ":p"): {"cwd": cwd} for t, cwd in state.get("cwds", {}).items()}
        for pane, info in state.get("panes", {}).items():
            if not tab_closed(state, pane.replace(":p", ":t")):
                panes.setdefault(pane, {}).update(info)
        for name, pane in state.get("started_panes", {}).items():
            if pane in panes and agent_get_error(["agent", "get", name], state) != "agent_not_found":
                panes[pane].update(agent_status=os.environ.get("FAKE_HERDR_AGENT_STATUS", "idle"),
                                   focused=os.environ.get("FAKE_HERDR_FOCUSED") == "1")
        return {"panes": [{"pane_id": pane, "tab_id": pane.replace(":p", ":t"),
                           "workspace_id": pane.split(":")[0], **info} for pane, info in panes.items()]}
    if args[:2] == ["pane", "process-info"]:
        return {"process_info": {"shell_pid": 1, "foreground_process_group_id": 1}}
    return None


def remember_tab(state, tab, label, cwd):
    state.setdefault("labels", {})[tab] = label
    state.setdefault("cwds", {})[tab] = cwd


def answer_tabs(args, state, save, reply):
    """Save a state_change, and reply to tab_listing's commands."""
    if state_change(args, state):
        save()
    listed = tab_listing(args, state)
    if listed is not None:
        reply({"result": listed})


def made_worktrees(state):
    """`worktree list`'s worktrees: those `worktree create` made, each open as its workspace."""
    return [{"path": w["worktree"]["checkout_path"], "is_linked_worktree": True, "open_workspace_id": w["workspace_id"]}
            for w in state["workspaces"] if w.get("worktree")]


def agent_get_error(args, state):
    """The error `agent get` answers with: agent_not_found for a name never started under FAKE_HERDR_STARTED_ONLY,
    else FAKE_HERDR_AGENT_GET (None: it answers)."""
    if os.environ.get("FAKE_HERDR_AGENTS") == "[]":
        return "agent_not_found"
    if os.environ.get("FAKE_HERDR_STARTED_ONLY") and args[2] not in state.get("started", []):
        return "agent_not_found"
    return os.environ.get("FAKE_HERDR_AGENT_GET")
