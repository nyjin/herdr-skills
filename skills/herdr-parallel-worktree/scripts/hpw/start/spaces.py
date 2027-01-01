"""Which herdr space a worktree of a repository belongs under; placement asks here for every worker.

A space counts only when `herdr worktree create --workspace <it>` would make the worktree in this repository:
herdr takes the repository from the space's binding and refuses a space bound to a linked worktree; an unbound
space goes by its cwd.
1. The session's own space, when bound to the repository, or unbound and the space herdr knows for it.
2. Else the space herdr knows for the repository (`worktree list`: source_workspace_id), unless bound elsewhere.
3. Else none: the caller must not let herdr make a new top-level space.
"""
import os


def _result(reply):
    return reply.get("result") if isinstance(reply, dict) and isinstance(reply.get("result"), dict) else None


def _counts(info, key, named):
    """Whether herdr would make a worktree of the repository `key` from this space (`workspace get` result)."""
    bound = (info.get("workspace") or {}).get("worktree")
    if not bound:
        return named            # unbound: herdr goes by the space's cwd, which is how it named this space
    ws_key = bound.get("repo_key")
    return (not bound.get("is_linked_worktree") and isinstance(ws_key, str) and isinstance(key, str)
            and os.path.realpath(ws_key) == os.path.realpath(key))


def repo_space(root, current, herdr):
    """(workspace id or None, why: "current", "repo-space", "none" or "herdr-error"); `herdr(args)` returns parsed
    JSON or None. A failed call is "herdr-error", never "none": an outage is not an empty sidebar."""
    listed = _result(herdr(["worktree", "list", "--cwd", root]))
    if listed is None:
        return None, "herdr-error"
    source = listed.get("source") or {}
    known, key = source.get("source_workspace_id"), source.get("repo_key")
    for ws, why in ((current, "current"), (known, "repo-space")):
        if not isinstance(ws, str) or not ws or (why == "repo-space" and ws == current):
            continue
        info = _result(herdr(["workspace", "get", ws]))
        if info is None:
            return None, "herdr-error"
        if _counts(info, key, ws == known):
            return ws, why
    return None, "none"
