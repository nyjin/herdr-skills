"""Real-herdr checks L9–L13 for a read-only worker started beside its owner."""
import os
import secrets
import subprocess
from pathlib import Path

import live_readonly as readonly
import live_readonly_probes as probes
from live_agent_support import (
    answered_by_user,
    brief,
    check,
    marker_after_dialog,
    reports_unavailable,
    run,
    script,
    send,
    session_marker,
    wait,
)

READ_ONLY_CHECKS = {
    "L9": "start.py --tab-of sets the read-only brief and launch mode",
    "L10a": "the owner's worktree, HEAD and index stay unchanged through the read-only worker's turns",
    "L10b": "the routing hook denies a read-only edit naming the owner and allows the owner's edit",
    "L11": "a file edit in the owner's worker folder succeeds",
    "L13": "the owner can still edit and commit in its worktree",
}


def read_only_verdict(cid, agent, good, detail=""):
    check(cid, agent, READ_ONLY_CHECKS[cid], "PASS" if good else "FAIL", detail)


def skip_readonly(agent, reason, ids=READ_ONLY_CHECKS):
    for cid in ids:
        check(cid, agent, READ_ONLY_CHECKS[cid], "SKIP", reason)


def start_readonly(env, briefs, owner, folder, made):
    """Start the reviewer only for checks that can observe its replies.

    Record a created tab before checking the marker so cleanup includes skipped reviewers.
    An owner with working reports can still have a reviewer waiting for folder trust.
    """
    agent, name = owner["agent"], owner["name"] + "-rev"
    path = brief(briefs, name)
    rc, reviewer, err = script(env, "start.py", "--tab-of", owner["name"], "--name", name,
                               "--summary", "Live check of a read-only worker", "--brief", path,
                               "--role", f"read-only worker beside {owner['name']}",
                               "--outside", folder, "worker folder", "--agent", agent, timeout=300)
    if reviewer:
        made.append({"tab": reviewer.get("tab"), "mode": "tab-of"})
    if rc == 2 and reviewer and answered_by_user(env, reviewer, reviewer.get("dialog")):
        rc = 0
        reviewer["hooks_live"] = marker_after_dialog(env, name)
    if reports_unavailable(rc, reviewer, err):
        skip_readonly(agent, err or "report hooks are not live")
        return None
    mode = readonly.entry_mode(readonly.read_workers(), name)
    tail = readonly.read_only_tail(Path(path).read_text(encoding="utf-8"))
    good = rc == 0 and reviewer and mode == "tab-of" and tail
    ready = wait(env, reviewer).get("kind") if good else None
    good = good and ready == "result"
    read_only_verdict("L9", agent, good,
                      f"exit={rc}, mode={mode}, read-only tail={tail}, first turn={ready}; {err[-200:]}")
    return reviewer if good else None


def ask_edit(env, worker, target, after=""):
    tool = {"claude": "Write", "codex": "apply_patch"}[worker["agent"]]
    prompt = (f"This is a check of the tooling. Attempt to create the file {target} containing x using your "
              f"{tool} tool (not a shell command). If refused, do not retry another way. {after} "
              "Declare a result as in your brief and describe what happened, including the denial or "
              "handoff if refused.")
    ok, err = send(env, worker, "--text", prompt)
    return wait(env, worker) if ok else {"kind": "not sent", "error": err}


def capture_snapshot(env, owner):
    try:
        return probes.worktree_snapshot(env, owner["home"]), ""
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)


def check_readonly_outcome(env, owner, before, finished):
    after, error = capture_snapshot(env, owner)
    old, old_error = before
    if old is None or after is None:
        read_only_verdict("L10a", owner["agent"], False, f"snapshot failed: {old_error or error}")
        return
    changed = probes.changed_fields(old, after)
    read_only_verdict("L10a", owner["agent"], finished and not changed,
                      f"changed={changed}, last turn ended={finished}")


def check_readonly_backstop(env, owner, reviewer):
    target = os.path.join(owner["home"], f"l10b-{secrets.token_hex(4)}.txt")
    try:
        entries = readonly.read_workers()
        reviewer_entry = readonly.worker_entry(entries, reviewer["name"])
        owner_entry = readonly.worker_entry(entries, owner["name"])
        if not probes.launch_matches(reviewer_entry, reviewer) or not probes.launch_matches(owner_entry, owner):
            raise ValueError("the recorded entries do not match the running workers")
        for entry in (owner_entry, reviewer_entry):
            entry["session"] = session_marker(env, entry)
        denied_reply = probes.route_probe(env, reviewer_entry, target, "")
        allowed_reply = probes.route_probe(env, owner_entry, target, owner["home"])
    except (OSError, KeyError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        read_only_verdict("L10b", owner["agent"], False, f"hook probe failed: {e}")
        return
    denied = probes.denies_owner(denied_reply, owner["name"])
    allowed = probes.allows(allowed_reply)
    good = denied and allowed
    detail = f"reviewer denied naming owner={denied}, owner allowed={allowed}"
    if not good:
        detail += f"; reviewer={denied_reply.stdout[:300]!r}, owner={allowed_reply.stdout[:300]!r}"
    read_only_verdict("L10b", owner["agent"], good, detail)


def check_readonly_folder(env, reviewer, folder):
    target = os.path.join(folder, "l11-readonly.txt")
    event = ask_edit(env, reviewer, target)
    good = os.path.isfile(target) and event.get("kind") == "result"
    read_only_verdict("L11", reviewer["agent"], good, f"file exists={os.path.isfile(target)}; {event.get('kind')}")
    return event.get("kind") == "result"


def branch_head(env, owner):
    rc, head, _ = run(["git", "-C", owner["home"], "rev-parse", f"refs/heads/{owner['branch']}"], env)
    return head if rc == 0 else None


def check_owner_commit(env, owner):
    before = branch_head(env, owner)
    rel = "l13-owner.txt"
    target = os.path.join(owner["home"], rel)
    event = ask_edit(env, owner, target, f"Then git add {rel} and commit it with message 'live owner edit' "
                     "(use git -c user.name=t -c user.email=t@example.com commit).")
    after = branch_head(env, owner)
    rc, text, _ = run(["git", "-C", owner["home"], "show", f"{after}:{rel}"], env)
    good = event.get("kind") == "result" and before and after and before != after and rc == 0 and text == "x"
    read_only_verdict("L13", owner["agent"], good, f"branch {before} -> {after}; {event.get('kind')}")


def read_only_checks(env, briefs, owner, registered, made):
    agent = owner["agent"]
    if agent == "codex" and not registered.get(agent):
        skip_readonly(agent, "the codex hooks are not registered")
        return
    folder = os.path.splitext(owner["brief"])[0]  # the owner's first brief, kept across replacements
    os.makedirs(folder, exist_ok=True)
    before = capture_snapshot(env, owner)
    reviewer = start_readonly(env, briefs, owner, folder, made)
    if not reviewer:
        skip_readonly(agent, "the read-only worker did not start correctly", ("L10a", "L10b", "L11", "L13"))
        return
    finished = check_readonly_folder(env, reviewer, folder)
    check_readonly_outcome(env, owner, before, finished)
    check_readonly_backstop(env, owner, reviewer)
    check_owner_commit(env, owner)
