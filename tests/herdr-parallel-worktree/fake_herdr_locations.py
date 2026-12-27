"""Fake herdr workspace and pane locations, including closed tabs and workspaces."""
import os


def close_tab(state, tab):
    label = state.get("labels", {}).pop(tab, None)
    state.get("cwds", {}).pop(tab, None)
    state.setdefault("closed_tabs", []).append(tab)
    state["started"] = [name for name in state.get("started", []) if name != label]


def close_workspace(state, workspace):
    """Remove the workspace and its tabs, retaining the worktree on disk."""
    state["workspaces"] = [w for w in state["workspaces"] if w["workspace_id"] != workspace]
    state.setdefault("closed_workspaces", []).append(workspace)
    for tab in list(state.get("labels", {})):
        if tab.split(":")[0] == workspace:
            close_tab(state, tab)


def next_workspace(state):
    index = state.get("next_workspace", len(state["workspaces"]) + 1)
    state["next_workspace"] = index + 1
    return f"wf{index}"


def workspace_closed(state, workspace):
    return workspace in state.get("closed_workspaces", [])


def tab_closed(state, tab):
    return tab in state.get("closed_tabs", []) or workspace_closed(state, tab.split(":")[0])


def open_worktree(state, path, label, save):
    for workspace in state["workspaces"]:
        if workspace["worktree"]["checkout_path"] == path:
            return {"already_open": True, "workspace": workspace}
    workspace = {"workspace_id": next_workspace(state), "label": label, "worktree": {"checkout_path": path}}
    state["workspaces"].append(workspace)
    save()
    return {"already_open": False, "workspace": workspace}


def workspace_get(state, workspace, reply):
    if workspace_closed(state, workspace):
        reply({"error": {"code": "workspace_not_found"}}, 1)
    reply({"result": {"workspace": {"workspace_id": workspace,
                                    "worktree": {"repo_key": os.environ.get("FAKE_HERDR_REPO_KEY", "")}}}})


def tab_get(state, tab, reply):
    if tab_closed(state, tab):
        reply({"error": {"code": "tab_not_found"}}, 1)
    reply({"result": {"tab": {"tab_id": tab, "agent_status": "idle", "focused": False,
                              "label": state.get("labels", {}).get(tab)}}})


def pane_get(state, pane, reply):
    tab = pane.replace(":p", ":t")
    if tab_closed(state, tab):
        reply({"error": {"code": "pane_not_found"}}, 1)
    reply({"result": {"pane": {"pane_id": pane, "tab_id": tab, "workspace_id": pane.split(":")[0],
                               "agent_status": os.environ.get("FAKE_HERDR_PANE_STATUS", "working"),
                               "agent": "claude", "session_id": "fake-session",
                               "focused": os.environ.get("FAKE_HERDR_FOCUSED") == "1", **state.get("panes", {}).get(pane, {})}}})


def answer_locations(args, state, opt, save, reply):
    command = args[:2]
    if command == ["workspace", "get"] and len(args) > 2:
        workspace_get(state, args[2], reply)
    if command == ["workspace", "list"]:
        reply({"result": {"workspaces": state["workspaces"]}})
    if command == ["worktree", "open"]:
        reply({"result": open_worktree(state, opt("--path"), opt("--label"), save)})
    if command == ["workspace", "close"] and len(args) > 2:
        close_workspace(state, args[2])
        save()
        reply({"result": {"type": "ok"}})
    if command == ["tab", "get"] and len(args) > 2:
        tab_get(state, args[2], reply)
    if command == ["pane", "get"]:
        pane_get(state, args[2] if len(args) > 2 else "", reply)
