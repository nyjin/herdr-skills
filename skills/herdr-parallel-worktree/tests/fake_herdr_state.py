"""The answers tests/fake_herdr.py takes from its state.json: the tabs `tab create` made, the names `agent start`
started and the worktrees `worktree create` made."""
import os


def state_change(args, state):
    """`tab close` forgets the tab; `agent start` records its name for FAKE_HERDR_STARTED_ONLY. Whether it was one."""
    if args[:2] == ["tab", "close"] and len(args) > 2:
        state.get("labels", {}).pop(args[2], None)
        state.get("cwds", {}).pop(args[2], None)
        return True
    if args[:2] == ["agent", "start"]:
        state.setdefault("started", []).append(args[2])
        return True
    return False


def tab_listing(args, state):
    """`tab list` and `pane list` (every tab `tab create` made and nothing closed); `pane process-info`, a shell at
    its prompt; None for any other command."""
    if args[:2] == ["tab", "list"]:
        return {"tabs": [{"tab_id": t, "label": label} for t, label in state.get("labels", {}).items()]}
    if args[:2] == ["pane", "list"]:
        return {"panes": [{"pane_id": t.replace(":t", ":p"), "tab_id": t, "workspace_id": t.split(":")[0],
                           "cwd": cwd} for t, cwd in state.get("cwds", {}).items()]}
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
    if os.environ.get("FAKE_HERDR_STARTED_ONLY") and args[2] not in state.get("started", []):
        return "agent_not_found"
    return os.environ.get("FAKE_HERDR_AGENT_GET")
