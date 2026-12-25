"""Live worker startup, cleanup and fresh-session checks L14 and L15."""
import json
import os
import secrets
import sys

from live_agent_support import (
    SCRIPTS,
    answered_by_user,
    brief,
    check,
    marker_after_dialog,
    reports_unavailable,
    result_text,
    run,
    script,
    send,
    wait,
)

sys.path.insert(0, SCRIPTS)
import agy_trust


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


def skip_unavailable(cid, agent, rc, out, err):
    """Skip a session before waiting on a report that cannot arrive.

    A refusal has only stderr. A dialog may instead leave the marker pending until the user answers it.
    The caller has already recorded any tab it must clean up.
    """
    if reports_unavailable(rc, out, err):
        check(cid, agent, "worker reports", "SKIP", err or "report hooks are not live")
        return True
    return False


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
    if skip_unavailable("L1", agent, rc, out, err):
        return None
    if rc != 0:
        check("L1", agent, "start.py exits 0", "FAIL", f"exit {rc}: {err[-300:] or (out or {}).get('dialog', '')}")
        return None
    return out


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
    if skip_unavailable("L14", agent, rc, new, err):
        return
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
    # Keep the identity from placement across the wait. Looking it up again here would
    # hide reuse of a checkout between picking this worker and asking for its removal.
    rc, cleaned, err = script(env, "runs.py", "clean", "--root", repo, "--worktree", out["home"],
                              "--name", out["name"], "--branch", out["branch"], timeout=300)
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
    if skip_unavailable("L15", agent, rc, new, err):
        return
    event = wait(env, out) if rc == 0 else {}
    good = rc == 0 and event.get("kind") == "done"
    new_session = event.get("session")
    if cleaned.get("session"):
        good = good and bool(new_session) and cleaned["session"] != new_session
    check("L15", agent, "runs.py clean and start.py --existing", "PASS" if good else "FAIL", err[-300:])
