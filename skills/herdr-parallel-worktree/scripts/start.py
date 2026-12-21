#!/usr/bin/env python3
"""Start a worker of any agent (claude, codex, agy) in a tab of its own, in one call (SKILL.md steps 1-3).

Usage:
  start.py --name N --summary S --brief FILE [--agent A] [--model M] [--effort E] [--arg=X]...
           [--role R] [--outside PATH REASON]... [--then FILE] [--draft FILE]
           ( --root ROOT --branch B (--base C | --existing) [--path P] [--trust-repository] [--label L]
           | --dir DIR | --tab-of WORKER | --replace [--force-replace] )

Modes: --root, a new worker in a new worktree, named in its brief (--base resolves in ROOT, the checkout it starts
from; a base at the tip of ROOT's branch starts from that branch by name; a relative --path resolves against the main
checkout; --label names herdr's workspace, default N); --dir, a worker without a worktree, working in DIR; --tab-of
W, another tab in recorded worker W's worktree; --replace, a fresh tab in place of the recorded tab N (base: null). Only --root and
--dir fire pre-start and post-start. A name a herdr agent has is refused (--replace takes its own), and --root also
refuses a name whose brief names a worktree that still exists. --replace refuses, and leaves the tab open, while the
agent is working or blocked, its own background task runs (agents.json `background`) or the user is looking at its
tab; --force-replace replaces it anyway, once the user agreed. An absent agents.json entry fails with
"no tab named <name> is recorded in <registry path>".

DATA_DIR/agents.json (DATA_DIR = ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree)
is a JSON object keyed by worker name. Each entry records name, agent, model, effort, mode (worktree, dir, tab-of),
pane, tab, workspace, placement, root (source checkout), home (worktree or directory), started_at and marker_until
(milliseconds), session (the agent's session id, null until reported), hooks_live (true when the report hook
takes the start marker, false when reports are unavailable, null while awaiting the marker), and result_path
(the file the worker writes when hooks are unavailable). Entries first created by a reopen may omit placement
and other start-only fields. Optional wait/report state: reported, quiet, background
(true while the worker's own background task runs), gone_told, approval_told, result_seen (mtime in milliseconds).

Exit codes:
  0  started. JSON on stdout: name, agent, model, effort, mode, placement, space, workspace, why, tab, pane, home,
     branch, base, brief, reused_root_tab, reuse_skipped, handlers, still_running, settled, status, agy_trusted,
     recorded (["agents.json"]), hooks_live (false: the worker writes result_path itself; null: a dialog holds it),
     result_path, steps ({pre-start, post-start}: name, kind, result: ok | failed | not run | sent with the start,
     error), task_sent and, when false, task_line; result_line_sent; notice_config on the repository's first worker.
  2  a dialog is open on the worker's screen: the same plus "dialog". Nothing was answered; do not start it again.
  4  started and recorded, but the task was not sent (failed_step: a post-start step, or start.py stopped).
  1  failure (a usage error, a pre-start step, or a call inside a worker), the reason on stderr. Nothing is
     recorded; the message names what was left in place (worktree and branch, workspace, tab) and, for --replace,
     whether the tab it was to replace was already closed.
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
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "hooks"))
import agents  # noqa: E402
import agy_trust  # noqa: E402
import config  # noqa: E402
import dialogs  # noqa: E402
import herdr_cli  # noqa: E402
import owners  # noqa: E402
import steps  # noqa: E402
import tabs  # noqa: E402

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
LAST_LINE = "Do not push or open a pull request."   # the closing paragraph's last sentence (finalize-brief.py)
RUNNING = ("working", "idle", "done")
MARKER_MS = 15000          # how long start.py waits for the start marker
MARKER_WINDOW_MS = 20000   # how long after the start a SessionStart counts as the worker's own
DIALOG_WINDOW_MS = 600000  # the same, when a dialog holds the start until the user answers it
STEP_WAIT_MS = 600000   # how long a post-start prompt step's turn may take
ROOT_ONLY = ("branch", "base", "existing", "path", "trust_repository", "label")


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
    return herdr_cli.call(*args, timeout=120)


def git(cwd, *args):
    return run(["git", "-C", cwd, *args])


def finalize(brief, a, home, read_only=False):
    """Finalize a copy during preflight or the actual brief after placement.

    A new beside-worker tab is read-only at preflight. After placement, the mode determines whether to pass
    --read-only, since a replacement may also belong to a beside-worker tab even in a directory without a branch.
    """
    args = [sys.executable, script("finalize-brief.py"), brief] + (["--read-only"] if read_only else [])
    if a.dir:
        args += ["--workdir", home]
    else:
        args += ["--worktree", home] + (["--branch", a.branch] if a.branch else []) + ["--name", a.name]
        args += ["--repository", a.repository] if a.repository else []
    args += ["--role", a.role] if a.role else []
    for path, reason in a.outside or []:
        args += ["--outside", path, reason]
    args += ["--then", a.then] if a.then else []
    args += ["--agent", a.kind]   # an agy brief carries the worker role (its SessionStart adds no context)
    args += ["--result-path", a.result_path] if a.ask_result_file else []
    return run(args)


def finalize_home(a, s):
    return finalize(a.brief, a, s.home, read_only=s.mode == "tab-of")


def hooks_registered(agent):
    """claude gets its report hooks through --settings; codex and agy only once `manage.py agent-hooks` ran."""
    if agent == "claude":
        return True
    rc, out, _ = run([sys.executable, os.path.join(HERE, "hooks", "manage.py"), "agent-hooks", "status",
                      "--skill-dir", os.path.dirname(HERE)])
    try:
        return rc == 0 and bool(json.loads(out).get(agent))
    except ValueError:
        return False


def wait_for_marker(name):
    """Whether the worker's SessionStart hook took the start marker within HERDR_PW_MARKER_MS (default 15 s)."""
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
    """The agents.json entry for `name`, placed where herdr now has its pane (a reopen moves it), with `focused`:
    whether the user is looking at that pane."""
    entry = tabs.get(name)
    if not entry:
        raise Failed(f"no tab named {name} is recorded in {tabs.registry_path()}")
    entry = dict(entry)
    info, _ = herdr("pane", "get", entry.get("pane") or "")
    pane = (info or {}).get("pane") or {}
    entry["tab"] = pane.get("tab_id") or entry.get("tab")
    entry["workspace"] = pane.get("workspace_id") or entry.get("workspace")
    entry["focused"] = bool(pane.get("focused"))
    if not entry["workspace"]:
        raise Failed(f"cannot tell the workspace of {name}: its pane {entry.get('pane')} is gone")
    return entry


def close_if_labelled(tab, name):
    """Close the tab only while it carries the worker's label: after a herdr restart its id may name another tab.
    Whether it was closed."""
    info, _ = herdr("tab", "get", tab)
    if ((info or {}).get("tab") or {}).get("label") == name:
        return herdr("tab", "close", tab)[1] is None
    return False


def home_branch(home):
    rc, branch, _ = git(home, "symbolic-ref", "--short", "-q", "HEAD")
    return branch if rc == 0 and branch else None


def parse(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    p.add_argument("--summary", required=True, help="one line: what the worker is for")
    p.add_argument("--brief", required=True, help="the filled brief; finalized in place")
    p.add_argument("--agent", choices=agents.AGENTS, help="default: the config's defaultAgent")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--arg", action="append", help="replaces the agent's configured args; write --arg=VALUE")
    p.add_argument("--role", help="the worker's role, written to the brief's Environment section")
    p.add_argument("--outside", nargs=2, action="append", metavar=("PATH", "REASON"),
                   help="absolute path outside the worktree the brief allows the worker to write in, and why (repeatable)")
    p.add_argument("--then", metavar="FILE", help="file whose contents become the brief's On completion section, for work after committing")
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
    p.add_argument("--trust-repository", action="store_true", help="passed to herdr; only after the user checked")
    p.add_argument("--label", help="the label of a workspace herdr makes for the worktree (default: --name)")
    p.add_argument("--force-replace", action="store_true",
                   help="with --replace: replace the tab even while it works or the user looks at it; only after "
                        "the user agreed")
    def usage_error(message):   # exit 2 means a dialog is open; a mistyped call is a plain failure
        p.print_usage(sys.stderr)
        print(f"start.py: error: {message}", file=sys.stderr)
        sys.exit(1)
    p.error = usage_error
    a = p.parse_args(argv)
    if a.root and not (a.branch and (a.base or a.existing)):
        p.error("--root needs --branch and --base or --existing")
    if not a.root and any(getattr(a, k) for k in ROOT_ONLY):
        p.error("--branch, --base, --existing, --path, --trust-repository and --label go with --root only")
    if a.force_replace and not a.replace:
        p.error("--force-replace goes with --replace only")
    if a.dir:
        a.dir = os.path.abspath(a.dir)
    a.brief = os.path.abspath(a.brief)
    a.repository = None   # the main checkout of the worktree, known once it is placed (prepare_home)
    a.old_tab = None   # the recorded tab --replace replaces, once placed (place_beside)
    return a


def config_root(a):
    """A path in the repository whose config layer applies: the checkout, the directory or the recorded worktree."""
    return a.root or a.dir or (tabs.get(a.tab_of or a.name) or {}).get("home")


def set_up_agent(a, s):
    """Load the config; settle the agent, its model and effort, the result path, and whether its hooks report."""
    try:
        s.cfg = config.load(config_root(a))
        for event in ("pre-start", "post-start"):   # a left-over {{...}} fails before anything is made
            steps.prepare(event, events_of(a, s, event), {})
    except (config.ConfigError, steps.StepFailed) as e:
        raise Failed(str(e)) from e
    s.agent = a.kind = a.agent or s.cfg["defaultAgent"]
    s.model = a.model or s.cfg["agents"][s.agent]["model"]
    s.effort = a.effort or s.cfg["agents"][s.agent]["effort"]
    a.result_path = os.path.join(tabs.data_dir(), "results", f"{a.name}.md")
    s.hooks = hooks_registered(s.agent)
    a.ask_result_file = not s.hooks   # the brief asks for the result file before the worker reads it


def check_name_free(name):
    """Failed when a herdr agent has the name: agents.json, results/<name>.md and the briefs go by it."""
    info, err = herdr("agent", "get", name)
    if err == "agent_not_found":
        return
    if err:
        raise Failed(f"cannot tell whether a herdr agent is named {name} (herdr: {err}); the name is not used")
    status = ((info or {}).get("agent") or {}).get("agent_status")
    raise Failed(f"a herdr agent named {name} is running ({status}): pick another name")


def holds_worktree(brief):
    """Whether the brief's worktree exists with its branch checked out (owners.naming)."""
    wt = os.path.realpath(brief["worktree"])
    return os.path.isdir(wt) and bool(owners.naming([brief], wt, owners.current_branch(wt)))


def check_name_kept(name):
    """Failed when a brief gives the name to a worktree that still exists: that worker keeps its name."""
    for b in (b for b in owners.worktree_briefs() if b["name"] == name and holds_worktree(b)):
        raise Failed(f"worker {name} still has its worktree {os.path.realpath(b['worktree'])}: pick another name "
                     "(cleaning it up is the user's pick)")


def check_name_and_brief(a):
    if not NAME.match(a.name):
        raise Failed(f"invalid name {a.name!r}: it must match [a-z][a-z0-9_-]{{0,31}}")
    if not os.path.isfile(a.brief):
        raise Failed(f"brief not found: {a.brief}")
    with tempfile.TemporaryDirectory() as d:
        copy = os.path.join(d, "brief.md")
        shutil.copyfile(a.brief, copy)
        rc, _, err = finalize(copy, a, a.dir or "/pending-worktree", read_only=bool(a.tab_of))
        if rc != 0:
            raise Failed(err.replace(copy, a.brief))


def check_worktree_mode(a, cfg):
    if (a.agent or cfg["defaultAgent"]) == "agy":
        try:
            agy_trust.readable()
        except agy_trust.AgyTrustError as e:
            raise Failed(f"cannot trust an agy worktree: {e}") from e
    rc, out, err = run([sys.executable, script("runs.py"), "root", "--path", a.root])
    if rc != 0:
        raise Failed(err)
    if a.path and not os.path.isabs(os.path.expanduser(a.path)):   # a convention resolves against the repository
        a.path = os.path.normpath(os.path.join(json.loads(out)["root"], a.path))
    check_name_kept(a.name)


def replace_blockers(status, entry, focused):
    """Why a recorded worker must not be replaced (references/deliver.md, "Same session or a fresh one"): its agent's
    turn runs or waits on a dialog, its own background task runs, or the user is looking at its tab."""
    return ([f"its agent is {status}"] if status in herdr_cli.LIVE else []) \
        + (["its own background task runs"] if entry.get("background") else []) \
        + (["the user is looking at its tab"] if focused else [])


def check_replaceable(a):
    """Failed, leaving the tab open, when the worker --replace names may not be replaced now (--force-replace:
    the user agreed)."""
    entry = recorded_tab(a.name)
    info, err = herdr("agent", "get", a.name)
    if err and err != "agent_not_found":   # not found: its agent exited
        raise Failed(f"cannot tell whether {a.name} is working (herdr: {err}); its tab {entry['tab']} was not closed")
    blockers = replace_blockers(((info or {}).get("agent") or {}).get("agent_status"), tabs.get(a.name) or {},
                                entry["focused"])
    if blockers and not a.force_replace:
        raise Failed(f"{a.name} is not replaced: {'; '.join(blockers)}, and its tab {entry['tab']} was not closed. "
                     "Wait for its report, or ask the user; once they agree, --force-replace replaces it anyway.")


def precheck(a, cfg):
    """Everything that can fail before anything is made."""
    check_name_and_brief(a)
    if a.replace:   # the one mode that takes a live name: its own
        check_replaceable(a)
        return
    check_name_free(a.name)
    if a.tab_of:
        return
    if a.dir:
        if not os.path.isdir(a.dir):
            raise Failed(f"--dir must be an existing directory: {a.dir}")
        return
    check_worktree_mode(a, cfg)


def resolve_source(a):
    """(base commit, start point) for worktree mode, read from the checkout ROOT. The start point is ROOT's branch
    by name when the base is its tip, so the new branch's reflog names it (runs.py reads it back), else the commit;
    None for --existing."""
    if a.existing:   # the branch's tip: what the worker starts from
        rc, base, err = git(a.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{a.branch}")
        if rc != 0:
            raise Failed(f"branch {a.branch} does not exist in {a.root}")
        return base, None
    rc, base, err = git(a.root, "rev-parse", "--verify", "--quiet", f"{a.base}^{{commit}}")
    if rc != 0:
        raise Failed(f"cannot resolve --base {a.base} in {a.root}: {err or 'not a commit'}")
    branch = home_branch(a.root)
    tip = git(a.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[1] if branch else None
    return base, (branch if base == tip else base)


def in_a_worktree(entry):
    """Whether the recorded tab works in a worker's worktree: only a --root worker and the tabs beside it carry the
    repository root; a --dir worker and a tab beside one do not."""
    return entry.get("mode") != "dir" and bool(entry.get("root"))


def place_beside(a):
    """The place of the recorded tab a new tab joins (--tab-of) or replaces (--replace)."""
    entry = recorded_tab(a.tab_of or a.name)
    a.old_tab = entry if a.replace else None
    if not in_a_worktree(entry):   # its brief must not name the directory as a worktree
        a.dir = entry["home"]
    else:
        a.branch = home_branch(entry["home"])
    return {"placement": "tab-of" if a.tab_of else entry.get("placement"), "space": entry["workspace"],
            "workspace": entry["workspace"], "why": "beside " + (a.tab_of or a.name), "since": now_ms(),
            "worktree": entry["home"], "root": entry.get("root"), "mode": entry.get("mode")}


def place_args(a, start):
    if a.dir:
        return ["where", "--dir", a.dir]
    args = ["worktree", "--root", a.root, "--name", a.label or a.name, "--branch", a.branch]
    args += ["--existing"] if a.existing else ["--base", start]
    args += ["--path", a.path] if a.path else []
    args += ["--trust-repository"] if a.trust_repository else []
    return args


def place(a, start):
    if a.tab_of or a.replace:
        return place_beside(a)
    args = place_args(a, start)
    since = now_ms()
    rc, out, err = run([sys.executable, script("place.py"), *args])
    if rc != 0:
        raise Failed(err or "place.py failed")
    placed = json.loads(out)
    placed.setdefault("since", since)
    placed.setdefault("workspace", placed.get("space"))
    return placed


def trust_home(s):
    try:
        s.trusted = agy_trust.add(s.home)
    except (agy_trust.AgyTrustError, OSError) as e:
        raise Failed(f"cannot add {s.home} to agy's trusted workspaces: {e}") from e
    if s.trusted:
        s.made.append(f"agy trust for {s.home} in {agy_trust.settings_path()}")


def prepare_home(a, s):
    """Place the worker, finalize its brief there, delete the draft, and trust a new agy worktree."""
    s.placed = place(a, s.start)
    s.mode = "tab-of" if a.tab_of else s.placed["mode"] if a.replace else "dir" if a.dir else "worktree"
    s.home = a.dir if a.dir else s.placed["worktree"]
    if not a.dir:   # the brief names the worktree's repository: runs.py tells its workers from another's by it
        a.repository = owners.main_checkout_of(s.home, lambda args: owners.git(args, timeout=60))
    if a.root:
        s.made.append(f"worktree {s.home} (branch {a.branch}{'' if a.existing else ', new'})")
        if s.placed.get("placement") == "workspace":
            s.made.append(f"workspace {s.placed['workspace']}")
    rc, _, err = finalize_home(a, s)
    if rc != 0:
        raise Failed(err)
    if a.draft and os.path.exists(a.draft):
        os.remove(a.draft)
    if s.agent == "agy" and a.root:   # a worktree this call has just made (place.py never reuses one)
        trust_home(s)


def own_worktree(a, s):
    """HERDR_PW_HOME for the worker's tab: its worktree, "" for a tab in another worker's worktree, None (not set)
    for a worker without a worktree or a tab beside one."""
    if a.dir:
        return None
    return "" if "tab-of" in (s.mode, s.placed.get("mode")) else s.home


def home_args(a, s):
    home = own_worktree(a, s)
    return [] if home is None else ["--home", home]


def open_tab(a, s, reuse_root):
    placed, home = s.placed, s.home
    args = [sys.executable, script("worker-pane.py"), "--workspace", placed["workspace"], "--worktree", home,
            "--name", a.name, "--since", str(placed["since"])] + home_args(a, s)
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
                     + herdr_cli.pane_text(pane["pane"], lines=20))
    return pane


def close_replaced(a, s):
    """Close the tab --replace replaces, only once the new tab exists; s.replaced_closed says whether it was."""
    old = a.old_tab.get("tab") if a.replace else None
    if old and old != s.pane["tab"]:
        s.replaced_closed = close_if_labelled(old, a.name)


def show_brief(pane, brief):
    herdr("pane", "run", pane, f"command cat {shlex.quote(brief)}")   # an alias such as cat=bat must not change it
    _, err = herdr("pane", "wait-output", pane, "--match", LAST_LINE, "--source", "recent-unwrapped",
                   "--timeout", "15000")
    if err:
        text = herdr_cli.pane_text(pane, "recent-unwrapped", 5)
        if LAST_LINE not in text:   # not just a shell slow to report it
            raise Failed(f"the brief did not show in the worker's tab; it shows:\n{text}")


def events_of(a, s, event):
    """The event's steps; a tab beside a running worker (--tab-of, --replace) fires none."""
    return [] if a.tab_of or a.replace else s.cfg["events"][event]


def first_line(a, s):
    """The agent's first prompt: the task line, or with post-start steps the first one when it is a prompt."""
    s.task_line = line_of(f"[{a.name}] {a.summary}. Read the brief at {a.brief} and follow it.")
    post = steps.prepare("post-start", events_of(a, s, "post-start"), {})
    if not post:
        return s.task_line
    s.first_in_argv = post[0][1] == "prompt" and line_of(post[0][2]) == post[0][2]   # one line: herdr types it
    if s.first_in_argv:
        return post[0][2]
    return f"[{a.name}] Your task comes in a later message: wait for it."


def agent_command(a, s):
    """The agent's argv, its first prompt from first_line."""
    line = first_line(a, s)
    settings = agents.claude_settings(a.name) if s.agent == "claude" else None
    return agents.agent_argv(s.agent, s.cfg, line, model=s.model, effort=s.effort, args=a.arg, settings=settings)


def record_tab(a, s):
    # recorded before the agent starts, so its SessionStart hook can take the start marker (tabs.take_marker)
    s.old_entry = tabs.get(a.name)
    started = now_ms()
    tabs.record({"name": a.name, "agent": s.agent, "model": s.model, "effort": s.effort, "mode": s.mode,
                 "pane": s.pane["pane"], "tab": s.pane["tab"], "workspace": s.placed["workspace"],
                 "placement": s.placed.get("placement"), "root": a.root or s.placed.get("root"), "home": s.home,
                 "result_path": a.result_path, "started_at": started,
                 "marker_until": started + MARKER_WINDOW_MS if s.hooks else None, "session": None,
                 "hooks_live": None if s.hooks else False})
    s.tab_recorded = True


def herdr_agent_start(name, agent, pane, argv):
    """(herdr's result, error) of `herdr agent start`, asked again while herdr finds the pane busy."""
    for attempt in range(4):
        result, err = herdr("agent", "start", name, "--kind", agent, "--pane", pane, "--timeout", "20000",
                            "--", *argv)
        if err != "agent_pane_busy":
            return result, err
        if attempt < 3:
            time.sleep(1)
    raise Failed("herdr kept answering agent_pane_busy; the worker's tab shows:\n"
                 + herdr_cli.pane_text(pane, lines=20))


def name_running_agent(name, pane):
    """(status, dialog screen or None) after `agent start` timed out; Failed when no agent runs in the pane."""
    # herdr names the agent only when the turn ends: name it here
    info, _ = herdr("pane", "get", pane)
    status = ((info or {}).get("pane") or {}).get("agent_status")
    if status in RUNNING + ("blocked", "unknown"):   # unknown: an agent is there, its state not yet read
        _, err = herdr("agent", "rename", pane, name)
        if err:   # send.py, wait.py and the hooks find the worker by this name
            raise Failed(f"the agent runs in the worker's tab, but herdr could not name it {name}: {err}")
    if status in RUNNING + ("unknown",):
        return status, None
    if status == "blocked":
        return status, herdr_cli.pane_text(pane)
    raise Failed(f"herdr detected no agent in the worker's tab; it shows:\n{herdr_cli.pane_text(pane)}")


def start_agent(a, agent, pane, argv):
    """Returns (status, dialog screen or None)."""
    result, err = herdr_agent_start(a.name, agent, pane, argv)
    if err == "timeout":
        return name_running_agent(a.name, pane)
    if err == "agent_not_ready":
        return err, herdr_cli.pane_text(pane)
    if err:
        raise Failed(f"herdr agent start failed: {err}")
    status = result.get("status") or result.get("agent_status") or "working"
    return status, (herdr_cli.pane_text(pane) if status == "blocked" else None)


def visible_dialog(pane):
    """The screen when it shows a dialog, else None: herdr may report a dialog as idle (claude's --add-dir trust
    question)."""
    visible = herdr_cli.pane_text(pane)
    return visible if dialogs.open_dialog(visible) else None


def ask_for_result_file(a, s):
    a.ask_result_file = True
    finalize_home(a, s)


def await_reports(a, s):
    """Make sure the worker's result comes back: through its report hooks or, when they are not live, through the
    result file. Returns whether the result-file line was sent, or None when none was needed."""
    if not s.hooks:
        return None
    if s.dialog is not None:   # the agent starts once the user answers: keep the marker open
        tabs.update(a.name, marker_until=now_ms() + DIALOG_WINDOW_MS)
        if s.agent != "claude":   # codex hooks may be untrusted too: the brief, read after the dialog, asks
            ask_for_result_file(a, s)
        return None
    if wait_for_marker(a.name) or not tabs.close_marker(a.name, now_ms()):
        return None
    # registered is not live (not trusted, or skipped): the worker writes its section to the file itself
    ask_for_result_file(a, s)
    rc, _, _ = run([sys.executable, script("send.py"), "--name", a.name, "--text", result_line(a.result_path),
                    "--wait-ms", "2000"])
    return rc == 0


def worker(a, s):
    return steps.Worker(a.name, s.home, a.branch or home_branch(s.home) or "", config.main_checkout(s.home) or "",
                        s.agent)


def pre_start(a, s):
    """Run the pre-start steps in the new home; Failed on the first failing one, before the agent starts."""
    s.steps["pre-start"], failed = steps.run_event(worker(a, s), "pre-start", events_of(a, s, "pre-start"),
                                                   steps.Options(0))
    if failed:
        raise Failed(f"pre-start step {failed['name']} failed: {failed['error']}. The agent was not started.")


def not_run(post, first_in_argv):
    """The post-start steps as a dialog leaves them: none ran, but a first prompt that went out with the start."""
    prepared = steps.prepare("post-start", post, {})
    return [{"name": steps.label("post-start", st, prepared[:i]), "kind": kind,
             "result": "sent with the start" if i == 0 and first_in_argv else "not run"}
            for i, (st, kind, _) in enumerate(prepared)]


def send_task(a, s):
    try:
        _, refusal, prompt, _ = steps.deliver(a.name, s.task_line, STEP_WAIT_MS)
    except steps.StepFailed as e:
        refusal, prompt = str(e), None
    refusal = f"{refusal}: {prompt}" if refusal and prompt else refusal
    s.task_sent = not refusal
    if refusal:
        s.failed_step = {"name": "task", "kind": "prompt", "result": "failed", "error": refusal}


def first_line_answered(a, s):
    """Wait for the agent's answer to the line telling it to wait, so its report does not reach the orchestrator."""
    error = steps.wait_turn(a.name, s.sent_at, STEP_WAIT_MS)
    if error:
        s.failed_step = {"name": "first line", "kind": "prompt", "result": "failed", "error": error}
    return not error


def post_start(a, s):
    """Run the post-start steps, then send the task line; without steps the first prompt was the task."""
    post = events_of(a, s, "post-start")
    if not post:
        return
    s.task_sent = False
    if s.dialog is not None:   # the agent waits for the user: the steps and the task are not sent
        s.steps["post-start"] = not_run(post, s.first_in_argv)
        return
    if not s.first_in_argv and not first_line_answered(a, s):
        return
    first_sent = s.sent_at if s.first_in_argv else None
    opts = steps.Options(STEP_WAIT_MS, wait_last=True, first_sent_at=first_sent, take_reports=True,
                         results=s.steps["post-start"])   # filled as steps run: an interrupt still reports them
    _, s.failed_step = steps.run_event(worker(a, s), "post-start", post, opts)
    if not s.failed_step:
        send_task(a, s)


def start(a, s):
    """Make the worker, step by step; s keeps what each step made, for report and roll_back."""
    set_up_agent(a, s)
    precheck(a, s.cfg)
    s.base, s.start = resolve_source(a) if a.root else (None, None)
    prepare_home(a, s)
    pre_start(a, s)
    s.pane = open_tab(a, s, reuse_root=bool(a.root))
    s.made.append(f"tab {s.pane['tab']}")
    close_replaced(a, s)
    show_brief(s.pane["pane"], a.brief)
    argv = agent_command(a, s)
    record_tab(a, s)
    s.sent_at = now_ms()
    s.status, s.dialog = start_agent(a, s.agent, s.pane["pane"], argv)
    if s.dialog is None:
        s.dialog = visible_dialog(s.pane["pane"])
    s.line_sent = await_reports(a, s)
    s.recorded = ["agents.json"]
    post_start(a, s)
    try:
        s.notice = config.mark_initialized(s.home)
    except (OSError, config.ConfigError):   # the worker runs: a notice that cannot be marked is left for next time
        s.notice = None


def take_back_trust(s):
    try:
        agy_trust.remove(s.home)
    except (agy_trust.AgyTrustError, OSError):
        return
    s.made = [m for m in s.made if not m.startswith("agy trust")]


def roll_back(a, s, error):
    print(str(error), file=sys.stderr)
    if s.tab_recorded:   # nothing is recorded on failure; --replace puts back the entry of the tab it replaced
        if s.old_entry:
            tabs.record(s.old_entry)
        else:
            tabs.drop(a.name)
    if s.trusted:
        take_back_trust(s)
    if s.made:
        print("Left in place: " + "; ".join(s.made) + ". Remove them before starting this worker again; cleanup "
              "lists the worktree.", file=sys.stderr)
    if a.replace:   # a failure before place_beside has not looked the tab up: it is still the recorded one
        print(f"The worker it was to replace: its tab {(a.old_tab or tabs.get(a.name) or {}).get('tab')} "
              + ("was already closed, so its session no longer runs." if s.replaced_closed else "was not closed."),
              file=sys.stderr)


def report(a, s):
    """Print the start's JSON object; the exit code: 2 while a dialog holds the start, 4 when the task was not sent
    after the post-start steps, else 0."""
    out = {"name": a.name, "agent": s.agent, "model": s.model, "effort": s.effort, "mode": s.mode,
           "placement": s.placed["placement"], "space": s.placed.get("space"), "workspace": s.placed["workspace"],
           "why": s.placed.get("why"), "tab": s.pane["tab"], "pane": s.pane["pane"], "home": s.home,
           "branch": a.branch, "base": s.base, "brief": a.brief,
           **{k: s.pane.get(k) for k in ("reused_root_tab", "reuse_skipped", "handlers", "still_running", "settled")},
           "status": s.status, "agy_trusted": s.trusted, "recorded": s.recorded,
           "hooks_live": (tabs.get(a.name) or {}).get("hooks_live"), "result_path": a.result_path,
           "steps": s.steps, "task_sent": s.task_sent}
    for key, value in (("failed_step", s.failed_step), ("task_line", None if s.task_sent else s.task_line),
                       ("notice_config", s.notice)):
        if value:
            out[key] = value
    if s.line_sent is not None:
        out["result_line_sent"] = s.line_sent
    if s.dialog is not None:
        out["dialog"] = s.dialog
    print(json.dumps(out, ensure_ascii=False))
    return 2 if s.dialog is not None else 4 if s.failed_step else 0


def report_stop(a, s, error):
    """The report of a recorded worker whose start stopped; a failed step unless its task already went out."""
    s.failed_step = None if s.task_sent else {"name": "start.py", "result": "failed", "error": str(error)}
    return report(a, s)


def interrupted(signum, frame):   # a killed start still takes back the agy trust it added
    raise Failed(f"start.py was interrupted (signal {signum})")


def main(argv=None):
    worker = os.environ.get("HERDR_PW_WORKER")
    if worker:   # nested workers break herdr's tabs; checked before anything is parsed or made
        print(f"start.py: you are worker {worker}; workers do not start workers. Put a HERDR-HANDOFF block in your "
              "## Result instead.", file=sys.stderr)
        sys.exit(1)
    a = parse(argv)
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    # made: what exists once a later step fails
    s = SimpleNamespace(made=[], trusted=False, tab_recorded=False, home=None, old_entry=None, replaced_closed=False,
                        steps={"pre-start": [], "post-start": []}, task_sent=True, failed_step=None, notice=None,
                        recorded=None, first_in_argv=False)
    try:
        start(a, s)
    except Failed as e:
        if s.recorded:   # the worker runs and is recorded: what stopped start.py is reported, nothing undone
            return report_stop(a, s, e)
        roll_back(a, s, e)
        return 1
    return report(a, s)


def result_line(path):   # finalize-brief.py --result-path writes the same line
    return f"Also write your `## Result` or `## Question` section, as it stands, to {path}."


def line_of(text):
    return text.replace("\n", " ").replace("\t", " ")


if __name__ == "__main__":
    sys.exit(main())
