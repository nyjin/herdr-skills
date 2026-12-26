"""Clean an owner's selected worktree using runs.py's scan and agent facts."""
import os
import subprocess

import agy_trust
import config
import herdr_cli
import metadata
import sessions
import steps


def recorded_entry(w):
    entry = (sessions.tabs.get(w["name"]) or {}) if w["name"] else {}
    return entry if sessions.same(entry.get("home"), w["worktree"]) else {}


def lookup_agent(w):
    """Look up the owner again at the point a cleanup prompt needs it.

    A tab can close after scan, and the same name can come up in another checkout.
    Only a definitive missing-agent reply, or an answer identifying a different
    checkout, allows us to skip that prompt. Optional session clues are gathered
    separately before this check and never authorize removal.
    """
    if not w["name"]:
        return None
    info, error = herdr_cli.call("agent", "get", w["name"], timeout=30)
    if error == "agent_not_found":
        return None
    agent = (info or {}).get("agent")
    if error or not agent:
        raise steps.StepFailed(f"cannot check owner {w['name']}: {error or 'missing agent details'}")
    return agent


def own_agent(w):
    """Unknown cwd is unsafe to interpret as another checkout. Give herdr a second chance to fill it in."""
    for _ in range(2):
        agent = lookup_agent(w)
        if not agent:
            return None
        if agent.get("cwd") and agent.get("agent_status") not in (None, "", "unknown"):
            break
    else:
        raise steps.StepFailed(f"cannot determine owner {w['name']} status and cwd")
    cwd = os.path.realpath(agent["cwd"])
    return agent if os.path.commonpath([cwd, w["worktree"]]) == w["worktree"] else None


def owner_session(w, running):
    session = running.get("agent_session") or {}
    recorded = recorded_entry(w).get("session")   # legacy worker
    if session.get("value"):
        return session
    if running.get("pane_id"):
        try:
            recorded = metadata.tokens(running["pane_id"]).get("hpw_live")
        except RuntimeError:
            pass
    return {"value": recorded}


def reopen_clues(w):
    """Find the owner's session before its pane and worktree disappear."""
    running = own_agent(w) or {}
    agent = running.get("agent") or recorded_entry(w).get("agent")
    session = owner_session(w, running)
    found = sessions.judge(w["name"], agent, None, w["worktree"], session)
    latest = max(found, key=lambda f: (f.get("session") or {}).get("updated_at") or "", default={})
    return {"agent": latest.get("agent") or agent, "session": (latest.get("session") or {}).get("id"),
            "resume": latest.get("resume")}


def cleanup_steps(w, out, wait_ms):
    worker = steps.Worker(w["name"] or "", w["worktree"], w["branch"], w["root"], out["agent"] or "")
    event = config.load_main(worker.root)["events"]["pre-cleanup"]
    opts = steps.Options(wait_ms, wait_last=True, take_reports=True,
                         agent_runs=lambda: (own_agent(w) or {}).get("agent_status") in steps.RUNNING,
                         results=out["steps"])
    _, failed = steps.run_event(worker, "pre-cleanup", event, opts)
    return f"{failed['name']}: {failed['error']}" if failed else None


def cleanup_blocked(w, classify, *, after_steps=False):
    facts, blockers = classify(w, after_steps=after_steps)
    return facts["remove_command"], "; ".join(blockers) if blockers else None


def remove_worker(w, command, out):
    """Run the scan's removal command, then take back trust if the directory is gone."""
    try:
        p = subprocess.run(["sh", "-c", command], capture_output=True, text=True, timeout=120, check=False)
        error = (p.stderr or p.stdout).strip() or f"exit {p.returncode}" if p.returncode else None
    except (OSError, subprocess.TimeoutExpired) as e:
        error = str(e)
    out["removed"] = not os.path.lexists(w["worktree"])
    if error or not out["removed"]:
        out["failures"].append({"stage": "remove", "error": error or "worktree still exists"})
    if out["removed"]:
        try:
            out["agy_trust_removed"] = agy_trust.remove(w["worktree"])
        except (agy_trust.AgyTrustError, OSError) as e:
            out["failures"].append({"stage": "agy-trust", "error": str(e)})


def checked_cleanup(w, out, wait_ms, classify):
    _, blocked = cleanup_blocked(w, classify)
    if blocked:
        out["failures"].append({"stage": "check", "error": blocked})
        return
    try:
        error = cleanup_steps(w, out, wait_ms)
    except (config.ConfigError, steps.StepFailed, OSError) as e:
        error = str(e)
    if error:
        out["failures"].append({"stage": "pre-cleanup", "error": error})
        return
    command, blocked = cleanup_blocked(w, classify, after_steps=bool(out["steps"]))
    if blocked:
        out["failures"].append({"stage": "check", "error": blocked})
        return
    remove_worker(w, command, out)


def clean(w, wait_ms, classify):
    out = {k: w[k] for k in ("name", "root", "worktree", "branch")}
    out.update(agent=None, session=None, resume=None, steps=[], removed=False, agy_trust_removed=None, failures=[])
    try:
        out.update(reopen_clues(w))
    except (OSError, ValueError, steps.StepFailed):
        out["agent"] = recorded_entry(w).get("agent")   # a disappearing or unreadable session store is no blocker
    checked_cleanup(w, out, wait_ms, classify)
    return out
