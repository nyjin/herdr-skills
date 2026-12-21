"""L16: report delivery after a named wait on another worker."""
from live_agent_support import check, script
from live_worker_lifecycle import start_owner


def start_inbox_peer(agent, env, repo, briefs, made, first):
    """Start both before L1/L3's named wait, leaving the peer's report for L16."""
    if first.get("hooks_live") and env.get("HERDR_PANE_ID"):
        return start_owner(agent, env, repo, briefs, made, suffix="-inbox")
    return None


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
