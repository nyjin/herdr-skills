#!/usr/bin/env python3
"""Start a worker of any agent (claude, codex, agy) in a tab of its own, in one call.

Usage:
  start.py --name N --summary S --brief FILE [--agent A] [--model M] [--effort E] [--arg=X]...
           [--role R] [--outside PATH REASON]... [--then FILE] [--draft FILE]
           ( --root ROOT --branch B (--base C | --existing) [--path P] [--from-branch F] [--trust-repository]
             [--label L]
           | --dir DIR | --tab-of WORKER | --replace )

Modes:
  --root ...   a new worker with a worktree (SKILL.md steps 1-3), recorded in runs.json for cleanup and resume.
               ROOT is the checkout the worker starts from (the session's checkout, or the main checkout):
               --base resolves there (HEAD is its HEAD) and --from-branch defaults to its branch, or the base
               commit on a detached HEAD. A relative --path resolves against the repository's main checkout.
               --label names a workspace herdr makes for the worktree (default N; a dispatch plan's <plan> for
               <plan>-impl).
  --dir DIR    a worker without a worktree, working in DIR (outside git or ignored by it); not in runs.json.
  --tab-of W   another tab in recorded worker W's workspace and worktree (a dispatch plan's <plan>-rev): no
               placement, no first-tab reuse, not in runs.json.
  --tab-of and --replace find the worker's place in runs.json when it is an open run there, else in agents.json.
  --replace    a fresh tab in place of the recorded tab named N (a fresh <plan>-impl), in the same workspace and
               worktree: the new tab first, then the old one closed (so the workspace never loses its last tab and
               the agent name is free), then the agent started and `runs.py relocate` when N is in runs.json.

Inside a worker (HERDR_PW_WORKER set) it refuses at once, exit 1: workers do not start workers.

What it does, in order. Every check that can fail runs before anything is made: the config, the name, the brief
(finalized once on a copy), and a name an open run already holds.
1. Place the worker: `place.py worktree` (or `place.py where --dir`).
2. Finalize the brief with the worktree and branch (or --workdir DIR), --role, --outside, --then and the agent (an
   agy brief gets the worker role); delete --draft.
3. For an agy worker in a worktree just made: add the worktree to agy's trusted workspaces when it is not there
   yet (scripts/agy_trust.py), so agy does not ask; runs.py mark-cleaned takes exactly that entry out again.
4. Give it a tab of its own with HERDR_PW_WORKER=N (`worker-pane.py`; the new workspace's first tab only in
   worktree mode), print the brief there with `cat` and wait for its last line, so the user sees the task above
   the agent's start screen.
5. Attach the report hooks (scripts/hooks/report.py): claude gets DATA_DIR/settings/N.json through --settings
   (SessionStart, Stop, StopFailure, and PreToolUse on AskUserQuestion); codex and agy have them when
   `manage.py agent-hooks` registered them, and otherwise the brief asks the worker to write its `## Result` or
   `## Question` section to DATA_DIR/results/N.md itself. Record the tab (tabs.py) with marker_until = the start +
   20 s, so the worker's SessionStart hook can take the start marker.
   `herdr agent start N --kind A --pane P --timeout 20000 -- <agents.py agent_argv>`, the first line being
   "[N] S. Read the brief at FILE and follow it." (newlines and tabs as spaces). On `timeout` read the pane's
   status and name the agent (a failed rename is a failure: send.py and the hooks find the worker by name);
   retry `agent_pane_busy` up to three times, a second apart. Then read the visible screen for a dialog.
6. Wait up to 15 s (HERDR_PW_MARKER_MS) for the start marker. When none arrives (hooks registered but not
   trusted, or skipped), close the marker window, finalize the brief with --result-path and send the worker that
   line (send.py): its reports come through the result file. With a dialog open, the marker window stays open for
   10 minutes instead, and a codex or agy brief gets the --result-path line (the worker reads it after the dialog).
7. Record it: `runs.py add` (worktree mode). On a failure the tab registry entry is taken back.

Exit codes:
  0  started. One JSON object on stdout: name, agent, model, effort, mode, placement, space, workspace, why, tab,
     pane, home, branch, base, brief, reused_root_tab, reuse_skipped, handlers, still_running, settled, status,
     agy_trusted, recorded, hooks_live (true: the reports and guards are live; false: they are not, and the
     worker writes its section to result_path itself; null: a dialog holds the start), result_path, and
     result_line_sent when start.py had to send the result-path line.
  2  a dialog is open on the worker's screen (herdr `blocked` or `agent_not_ready`, or a dialog scripts/dialogs.py
     recognizes on the visible screen whatever herdr's status, since herdr may report a dialog as `idle`): the
     same object plus "dialog", the visible screen (40 lines). Nothing was answered. The worker is recorded: it
     exists, and once the user handles the dialog it carries on with its first line. Do not run start.py again for it.
  1  failure (a usage error too), the reason on stderr; nothing is recorded. When it fails after the worktree or
     tab was made, the message names what is left; an agy trust entry it added is taken out again, also when
     start.py is interrupted (SIGINT, SIGTERM).

HERDR_PW_QUIET_MS shortens worker-pane.py's wait for plugins (tests only).
"""
import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agents  # noqa: E402
import agy_trust  # noqa: E402
import dialogs  # noqa: E402
import tabs  # noqa: E402

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
LAST_LINE = "Do not push or open a pull request."   # the closing paragraph's last sentence (finalize-brief.py)
RUNNING = ("working", "idle", "done")
MARKER_MS = 15000          # how long start.py waits for the start marker
MARKER_WINDOW_MS = 20000   # how long after the start a SessionStart counts as the worker's own
DIALOG_WINDOW_MS = 600000  # the same, when a dialog holds the start until the user answers it


class Failed(Exception):
    pass


def now_ms():
    return int(time.time() * 1000)


def script(name):
    return os.path.join(HERE, name)


def run(cmd, env=None):
    p = subprocess.run(cmd, capture_output=True, text=True, env=env)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def herdr(*args):
    """(result, error_code): herdr's result on success, else None and its error code ("herdr_unavailable" when it
    could not be run or answered no JSON)."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None, "herdr_unavailable"
    out = p.stdout.strip() or p.stderr.strip()
    try:
        data = json.loads(out) if out else {}
    except ValueError:
        return None, "herdr_unavailable"
    if isinstance(data, dict) and data.get("error"):
        return None, (data["error"] or {}).get("code") or "herdr_error"
    if p.returncode != 0 or not isinstance(data, dict) or "result" not in data:
        return None, "herdr_unavailable"
    return data["result"], None


def pane_text(pane, source, lines):
    """What the pane shows: `herdr pane read` prints plain text, not JSON."""
    try:
        p = subprocess.run(["herdr", "pane", "read", pane, "--source", source, "--lines", str(lines)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.rstrip() if p.returncode == 0 else ""


def screen(pane, lines=40):
    return pane_text(pane, "visible", lines)


def git(cwd, *args):
    return run(["git", "-C", cwd, *args])


def finalize(brief, a, home, branch=None, workdir=False):
    args = [sys.executable, script("finalize-brief.py"), brief]
    if workdir:
        args += ["--workdir", home]
    else:
        args += ["--worktree", home] + (["--branch", branch] if branch else [])
    args += ["--role", a.role] if a.role else []
    for path, reason in a.outside or []:
        args += ["--outside", path, reason]
    args += ["--then", a.then] if a.then else []
    args += ["--agent", a.kind]   # an agy brief carries the worker role (its SessionStart adds no context)
    args += ["--result-path", a.result_path] if a.ask_result_file else []
    return run(args)


def hooks_registered(agent):
    """Whether the agent's report hooks are registered: claude gets them through --settings; codex and agy through
    `manage.py agent-hooks`."""
    if agent == "claude":
        return True
    rc, out, _ = run([sys.executable, os.path.join(HERE, "hooks", "manage.py"), "agent-hooks", "status",
                      "--skill-dir", os.path.dirname(HERE)])
    try:
        return rc == 0 and bool(json.loads(out).get(agent))
    except ValueError:
        return False


def wait_for_marker(name):
    """Whether the worker's SessionStart hook took the start marker within HERDR_PW_MARKER_MS (default 15 s) from
    now; the marker window stays open at least that long."""
    deadline = now_ms() + int(os.environ.get("HERDR_PW_MARKER_MS") or MARKER_MS)
    entry = tabs.get(name) or {}
    if (entry.get("marker_until") or 0) < deadline:
        tabs.update(name, marker_until=deadline)
    while True:
        if (tabs.get(name) or {}).get("hooks_live"):
            return True
        if now_ms() >= deadline:
            return False
        time.sleep(0.2)


def recorded_tab(name):
    """The tab registry's entry for `name`, with its place taken from runs.json when the worker is an open run
    there: runs.py relocate and mark-open (deliver.md, resume.md) move a worker without touching agents.json."""
    entry = tabs.get(name)
    if not entry:
        raise Failed(f"no tab named {name} is recorded in {tabs.registry_path()}")
    entry = dict(entry)
    if entry.get("mode") == "worktree" and entry.get("root"):
        rc, out, _ = run([sys.executable, script("runs.py"), "show", "--root", entry["root"], "--name", name])
        open_runs = [r for r in json.loads(out or "[]") if r.get("state") == "open"] if rc == 0 else []
        if open_runs:
            r = open_runs[-1]
            entry.update(pane=r["pane"], placement=r.get("placement") or entry.get("placement"), home=r["worktree"],
                         workspace=r["workspace"] if r.get("placement") != "tab" else None, tab=None)
    info, _ = herdr("pane", "get", entry.get("pane") or "")
    pane = (info or {}).get("pane") or {}
    entry["tab"] = pane.get("tab_id") or entry.get("tab")
    entry["workspace"] = entry.get("workspace") or pane.get("workspace_id")
    if not entry["workspace"]:
        raise Failed(f"cannot tell the workspace of {name}: its pane {entry.get('pane')} is gone")
    return entry


def close_if_labelled(tab, name):
    """Close the old tab only while it still carries the worker's label: after a herdr restart its id may name
    another tab, which is not this skill's to close."""
    info, _ = herdr("tab", "get", tab)
    if ((info or {}).get("tab") or {}).get("label") == name:
        herdr("tab", "close", tab)


def home_branch(home):
    rc, branch, _ = git(home, "symbolic-ref", "--short", "-q", "HEAD")
    return branch if rc == 0 and branch else None


def precheck(a, cfg):
    """Everything that can fail before anything is made."""
    if not NAME.match(a.name):
        raise Failed(f"invalid name {a.name!r}: it must match [a-z][a-z0-9_-]{{0,31}}")
    if not os.path.isfile(a.brief):
        raise Failed(f"brief not found: {a.brief}")
    with tempfile.TemporaryDirectory() as d:
        copy = os.path.join(d, "brief.md")
        shutil.copyfile(a.brief, copy)
        rc, _, err = finalize(copy, a, a.dir or "/pending-worktree", a.branch, workdir=bool(a.dir))
        if rc != 0:
            raise Failed(err.replace(copy, a.brief))
    if a.tab_of or a.replace:
        return
    if a.dir:
        if not os.path.isdir(a.dir):
            raise Failed(f"--dir must be an existing directory: {a.dir}")
        return
    if (a.agent or cfg["defaultAgent"]) == "agy":
        try:
            agy_trust.readable()
        except agy_trust.AgyTrustError as e:
            raise Failed(f"cannot trust an agy worktree: {e}")
    rc, out, err = run([sys.executable, script("runs.py"), "root", "--path", a.root])
    if rc != 0:
        raise Failed(err)
    if a.path and not os.path.isabs(os.path.expanduser(a.path)):   # a convention resolves against the repository
        a.path = os.path.normpath(os.path.join(json.loads(out)["root"], a.path))
    rc, out, err = run([sys.executable, script("runs.py"), "show", "--root", a.root, "--name", a.name])
    if rc != 0:
        raise Failed(err)
    if any(r.get("state") == "open" for r in json.loads(out or "[]")):
        raise Failed(f"an open run named {a.name} already exists: pick another name (cleaning up the earlier "
                     "worker is the user's pick)")


def resolve_source(a):
    """(base commit or None, from_branch) for worktree mode, read from the checkout ROOT."""
    base = None
    if a.base:
        rc, base, err = git(a.root, "rev-parse", "--verify", "--quiet", f"{a.base}^{{commit}}")
        if rc != 0:
            raise Failed(f"cannot resolve --base {a.base} in {a.root}: {err or 'not a commit'}")
    if a.existing:   # the branch's tip: what the worker starts from
        rc, base, err = git(a.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{a.branch}")
        if rc != 0:
            raise Failed(f"branch {a.branch} does not exist in {a.root}")
    if a.from_branch:
        return base, a.from_branch
    rc, branch, _ = git(a.root, "symbolic-ref", "--short", "-q", "HEAD")
    if rc == 0 and branch:
        return base, branch
    rc, head, _ = git(a.root, "rev-parse", "HEAD")
    return base, (base or head)


def place(a, base):
    if a.tab_of or a.replace:
        entry = recorded_tab(a.tab_of or a.name)
        a.old_tab = entry if a.replace else None
        if a.replace and entry.get("mode") == "dir":
            a.dir = entry["home"]
        else:
            a.branch = home_branch(entry["home"])
        return {"placement": "tab-of" if a.tab_of else entry.get("placement"), "space": entry["workspace"],
                "workspace": entry["workspace"], "why": "beside " + (a.tab_of or a.name), "since": now_ms(),
                "worktree": entry["home"], "root": entry.get("root"), "mode": entry.get("mode")}
    if a.dir:
        args = ["where", "--dir", a.dir]
    else:
        args = ["worktree", "--root", a.root, "--name", a.label or a.name, "--branch", a.branch]
        args += ["--existing"] if a.existing else ["--base", base]
        args += ["--path", a.path] if a.path else []
        args += ["--trust-repository"] if a.trust_repository else []
    since = now_ms()
    rc, out, err = run([sys.executable, script("place.py"), *args])
    if rc != 0:
        raise Failed(err or "place.py failed")
    placed = json.loads(out)
    placed.setdefault("since", since)
    placed.setdefault("workspace", placed.get("space"))
    return placed


def open_tab(a, placed, home, reuse_root):
    args = [sys.executable, script("worker-pane.py"), "--workspace", placed["workspace"], "--worktree", home,
            "--name", a.name, "--since", str(placed["since"])]
    if reuse_root and placed.get("root_tab") and placed.get("root_pane"):
        args += ["--root-tab", placed["root_tab"], "--root-pane", placed["root_pane"]]
    if os.environ.get("HERDR_PW_QUIET_MS"):
        args += ["--quiet-ms", os.environ["HERDR_PW_QUIET_MS"]]
    rc, out, err = run(args)
    if rc != 0:
        raise Failed(f"the worker's tab could not be created: {err}")
    pane = json.loads(out)
    if not pane.get("shell_ready"):
        raise Failed(f"the shell in the worker's tab {pane.get('tab')} did not reach its prompt; it shows:\n"
                     + screen(pane["pane"], 20))
    return pane


def show_brief(pane, brief):
    herdr("pane", "run", pane, f"cat {shlex.quote(brief)}")
    _, err = herdr("pane", "wait-output", pane, "--match", LAST_LINE, "--source", "recent-unwrapped",
                   "--timeout", "15000")
    if err:
        text = pane_text(pane, "recent-unwrapped", 5)
        if LAST_LINE not in text:   # not just a shell slow to report it
            raise Failed(f"the brief did not show in the worker's tab; it shows:\n{text}")


def start_agent(a, agent, pane, argv):
    """Returns (status, dialog screen or None)."""
    for attempt in range(4):
        result, err = herdr("agent", "start", a.name, "--kind", agent, "--pane", pane, "--timeout", "20000",
                            "--", *argv)
        if err != "agent_pane_busy":
            break
        if attempt < 3:
            time.sleep(1)
    else:
        raise Failed(f"herdr kept answering agent_pane_busy; the worker's tab shows:\n{screen(pane, 20)}")
    if err == "timeout":
        # the turn is still running, so herdr did not name the agent: read the pane and name it here
        info, _ = herdr("pane", "get", pane)
        status = ((info or {}).get("pane") or {}).get("agent_status")
        if status in RUNNING + ("blocked", "unknown"):   # unknown: an agent is there, its state not yet read
            _, err = herdr("agent", "rename", pane, a.name)
            if err:   # send.py, wait.py and the hooks find the worker by this name
                raise Failed(f"the agent runs in the worker's tab, but herdr could not name it {a.name}: {err}")
        if status in RUNNING + ("unknown",):
            return status, None
        if status == "blocked":
            return status, screen(pane)
        raise Failed(f"herdr detected no agent in the worker's tab; it shows:\n{screen(pane)}")
    if err == "agent_not_ready":
        return err, screen(pane)
    if err:
        raise Failed(f"herdr agent start failed: {err}")
    status = result.get("status") or result.get("agent_status") or "working"
    return status, (screen(pane) if status == "blocked" else None)


def main(argv=None):
    worker = os.environ.get("HERDR_PW_WORKER")
    if worker:   # nested workers break herdr's tabs; checked before anything is parsed or made
        print(f"start.py: you are worker {worker}; workers do not start workers. Put a HERDR-HANDOFF block in your "
              "## Result instead.", file=sys.stderr)
        sys.exit(1)
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    p.add_argument("--summary", required=True, help="one line: what the worker is for")
    p.add_argument("--brief", required=True, help="the filled brief; finalized in place")
    p.add_argument("--agent", choices=agents.AGENTS, help="default: the config's defaultAgent")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--arg", action="append", help="replaces the agent's configured args; write --arg=VALUE")
    p.add_argument("--role")
    p.add_argument("--outside", nargs=2, action="append", metavar=("PATH", "REASON"))
    p.add_argument("--then", metavar="FILE")
    p.add_argument("--draft", metavar="FILE", help="a draft to delete once the brief is finalized")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--root", help="worktree mode: the checkout the worker starts from")
    mode.add_argument("--dir", help="a worker without a worktree, working in DIR")
    mode.add_argument("--tab-of", metavar="WORKER", help="another tab in that recorded worker's worktree")
    mode.add_argument("--replace", action="store_true", help="a fresh tab in place of the recorded tab --name")
    p.add_argument("--branch")
    base = p.add_mutually_exclusive_group()
    base.add_argument("--base", help="the commit the new branch starts from (HEAD: ROOT's HEAD)")
    base.add_argument("--existing", action="store_true", help="check out an existing branch")
    p.add_argument("--path", help="the worktree path from the repository's convention")
    p.add_argument("--from-branch")
    p.add_argument("--trust-repository", action="store_true", help="passed to herdr; only after the user checked")
    p.add_argument("--label", help="the label of a workspace herdr makes for the worktree (default: --name)")
    def usage_error(message):   # exit 2 means a dialog is open; a mistyped call is a plain failure
        p.print_usage(sys.stderr)
        print(f"start.py: error: {message}", file=sys.stderr)
        sys.exit(1)
    p.error = usage_error
    a = p.parse_args(argv)
    if a.root and not (a.branch and (a.base or a.existing)):
        p.error("--root needs --branch and --base or --existing")
    if not a.root and (a.branch or a.base or a.existing or a.path or a.from_branch or a.trust_repository or a.label):
        p.error("--branch, --base, --existing, --path, --from-branch, --trust-repository and --label go with --root "
                "only")
    if a.dir:
        a.dir = os.path.abspath(a.dir)
    a.brief = os.path.abspath(a.brief)

    def interrupted(signum, frame):   # a killed start still takes back the agy trust it added
        raise Failed(f"start.py was interrupted (signal {signum})")
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    made = []   # what exists once a later step fails
    trusted = recorded_run = tab_recorded = False
    home = None
    try:
        try:
            cfg = agents.load_config(agents.config_path())
        except agents.ConfigError as e:
            raise Failed(f"{agents.config_path()}: {e}")
        agent = a.agent or cfg["defaultAgent"]
        model = a.model or cfg["agents"][agent]["model"]
        effort = a.effort or cfg["agents"][agent]["effort"]
        a.kind = agent
        a.result_path = os.path.join(tabs.data_dir(), "results", f"{a.name}.md")
        hooks = hooks_registered(agent)
        a.ask_result_file = not hooks   # the brief asks for the result file before the worker reads it
        precheck(a, cfg)
        base, from_branch = resolve_source(a) if a.root else (None, None)

        placed = place(a, base)
        mode = ("tab-of" if a.tab_of else placed["mode"] if a.replace else "dir" if a.dir else "worktree")
        home = a.dir if a.dir else placed["worktree"]
        if a.root:
            made.append(f"worktree {home} (branch {a.branch})")
        rc, _, err = finalize(a.brief, a, home, a.branch, workdir=bool(a.dir))
        if rc != 0:
            raise Failed(err)
        if a.draft and os.path.exists(a.draft):
            os.remove(a.draft)
        if agent == "agy" and a.root:   # a worktree this call has just made (place.py never reuses one)
            try:
                trusted = agy_trust.add(home)
            except (agy_trust.AgyTrustError, OSError) as e:
                raise Failed(f"cannot add {home} to agy's trusted workspaces: {e}")
            if trusted:
                made.append(f"agy trust for {home} in {agy_trust.settings_path()}")
        pane = open_tab(a, placed, home, reuse_root=bool(a.root))
        made.append(f"tab {pane['tab']}")
        if a.replace and a.old_tab.get("tab") and a.old_tab["tab"] != pane["tab"]:
            close_if_labelled(a.old_tab["tab"], a.name)   # only once the new tab exists
        show_brief(pane["pane"], a.brief)

        line = f"[{a.name}] {a.summary}. Read the brief at {a.brief} and follow it."
        line = line.replace("\n", " ").replace("\t", " ")
        settings = agents.claude_settings(a.name) if agent == "claude" else None
        argv_ = agents.agent_argv(agent, cfg, line, model=model, effort=effort, args=a.arg, settings=settings)
        old_entry = tabs.get(a.name)
        started = now_ms()
        # recorded before the agent starts, so its SessionStart hook can take the start marker (tabs.take_marker)
        tabs.record({"name": a.name, "agent": agent, "model": model, "effort": effort, "mode": mode,
                     "pane": pane["pane"], "tab": pane["tab"], "workspace": placed["workspace"],
                     "placement": placed.get("placement"), "root": a.root or placed.get("root"), "home": home,
                     "result_path": a.result_path, "started_at": started,
                     "marker_until": started + MARKER_WINDOW_MS if hooks else None, "session": None,
                     "hooks_live": None if hooks else False})
        tab_recorded = True
        status, dialog = start_agent(a, agent, pane["pane"], argv_)
        if dialog is None:   # herdr may report a dialog as idle (claude's --add-dir trust question, 2026-12-12)
            visible = screen(pane["pane"])
            dialog = visible if dialogs.open_dialog(visible) else None
        line_sent = None
        if hooks and dialog is not None:   # the agent starts once the user answers: keep the marker open
            tabs.update(a.name, marker_until=now_ms() + DIALOG_WINDOW_MS)
            if agent != "claude":   # codex hooks may be untrusted too: the brief, read after the dialog, asks
                a.ask_result_file = True
                finalize(a.brief, a, home, a.branch, workdir=bool(a.dir))
        elif hooks and not wait_for_marker(a.name) and tabs.close_marker(a.name, now_ms()):
            # registered is not live (not trusted, or skipped): the worker writes its section to the file itself
            a.ask_result_file = True
            finalize(a.brief, a, home, a.branch, workdir=bool(a.dir))
            rc, _, _ = run([sys.executable, script("send.py"), "--name", a.name, "--text",
                            result_line(a.result_path), "--wait-ms", "2000"])
            line_sent = rc == 0

        recorded = []
        if a.replace and mode == "worktree":
            root = placed.get("root") or home
            rc, out, _ = run([sys.executable, script("runs.py"), "show", "--root", root, "--name", a.name])
            if rc == 0 and any(r.get("state") == "open" for r in json.loads(out or "[]")):
                rc, _, err = run([sys.executable, script("runs.py"), "relocate", "--root", root, "--name", a.name,
                                  "--workspace", placed["workspace"], "--pane", pane["pane"], "--agent", agent]
                                 + (["--model", model] if model else []) + (["--effort", effort] if effort else []))
                if rc != 0:
                    raise Failed(f"runs.py relocate failed: {err}")
                recorded.append("runs.json")
        if a.root:
            rec = [sys.executable, script("runs.py"), "add", "--name", a.name, "--root", a.root,
                   "--branch", a.branch, "--base", base, "--from-branch", from_branch,
                   "--worktree", home, "--workspace", placed["workspace"], "--pane", pane["pane"],
                   "--placement", placed["placement"], "--brief", a.brief, "--summary", line_of(a.summary),
                   "--agent", agent]
            rec += (["--model", model] if model else []) + (["--effort", effort] if effort else [])
            rec += ["--agy-trusted"] if trusted else []
            rc, _, err = run(rec)
            if rc != 0:
                raise Failed(f"runs.py add failed: {err}")
            recorded_run = True
            recorded.append("runs.json")
        recorded.append("agents.json")
    except Failed as e:
        print(str(e), file=sys.stderr)
        if tab_recorded:   # nothing is recorded on failure; --replace keeps the tab it was to replace
            tabs.record(old_entry) if old_entry else tabs.drop(a.name)
        if trusted and not recorded_run:   # no record would ever let mark-cleaned take it out again
            try:
                agy_trust.remove(home)
                made = [m for m in made if not m.startswith("agy trust")]
            except (agy_trust.AgyTrustError, OSError):
                pass
        if made:
            print("Left in place: " + "; ".join(made) + ".", file=sys.stderr)
        return 1

    out = {"name": a.name, "agent": agent, "model": model, "effort": effort, "mode": mode,
           "placement": placed["placement"], "space": placed.get("space"), "workspace": placed["workspace"],
           "why": placed.get("why"), "tab": pane["tab"], "pane": pane["pane"], "home": home,
           "branch": a.branch, "base": base, "brief": a.brief,
           **{k: pane.get(k) for k in ("reused_root_tab", "reuse_skipped", "handlers", "still_running", "settled")},
           "status": status, "agy_trusted": trusted, "recorded": recorded,
           "hooks_live": (tabs.get(a.name) or {}).get("hooks_live"), "result_path": a.result_path}
    if line_sent is not None:
        out["result_line_sent"] = line_sent
    if dialog is not None:
        out["dialog"] = dialog
    print(json.dumps(out, ensure_ascii=False))
    return 2 if dialog is not None else 0


def result_line(path):   # finalize-brief.py --result-path writes the same line
    return f"Also write your `## Result` or `## Question` section, as it stands, to {path}."


def line_of(text):
    return text.replace("\n", " ").replace("\t", " ")


if __name__ == "__main__":
    sys.exit(main())
