#!/usr/bin/env python3
"""Start a worker of any agent (claude, codex, agy) in a tab of its own, in one call (SKILL.md steps 1-3).

Usage:
  start.py --name N --summary S --brief FILE [--agent A] [--model M] [--effort E] [--arg=X]...
           [--role R] [--outside PATH REASON]... [--draft FILE]
           ( --root ROOT --branch B (--base C | --existing) [--path P] [--label L]
           | --dir DIR | --tab-of WORKER | --replace [--force-replace] )

In the brief title, --name fills {{name}} and --summary fills {{summary}}. Fill all other placeholders before starting.
Claude workers receive SessionStart, Stop, StopFailure and AskUserQuestion hooks through --settings.
Modes: --root, a new worker in a new worktree, named in its brief (--base resolves in ROOT, the checkout it starts
from; --existing starts a fresh session on an existing branch, including a cleaned worker under its old name;
base in the JSON output is the existing branch tip at the start;
pre-start and post-start run as for any new worker; a base at the tip of ROOT's branch starts from that branch
by name; a relative --path resolves against the main checkout; --label names herdr's workspace, default N);
--dir, work in DIR without a worktree (outside git, refuse overlap with a running owner's folder);
--tab-of W, a read-only tab in owner W's worktree or target folder outside git;
--replace, a fresh session in the recorded worker's directory
or worktree (base: null), placed again if its former tab or workspace is closed. Only --root and
--dir fire pre-start and post-start. A name a herdr agent has is refused (--replace takes its own), and --root also
refuses a name whose brief names a worktree that still exists. A replacement owner must still hold the
worktree on the branch in its brief. Outside git, a replacement --dir owner must also pass the overlap check.
Both --dir and --replace say "started by another session" when another orchestrator pane holds the folder.
--replace refuses, and leaves the tab open, while the
agent is working or blocked, its own background task runs, the user is looking at its tab, or its pane
holds a declaration or hook-reported stop newer than the wait cursor. For an agy worker still shown as
working after its report, --replace checks again every 0.5 s for up to 5 s.
--force-replace replaces it anyway, once the user agreed. An absent agents.json entry fails with
"no tab named <name> is recorded in <registry path>".

DATA_DIR/agents.json (DATA_DIR = ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree)
is a JSON object keyed by worker name. Each entry records name, agent, model, effort, mode (worktree, dir, tab-of),
pane, tab, placement, root (source checkout), home (worktree or directory) and started_at (milliseconds).
The current workspace, start marker (hpw_live), session and background state come from herdr. Reopened entries may
omit placement and other start-only fields. orchestrator_pane and orchestrator_session identify the caller (when known).
--replace refreshes those from the caller, or keeps the recorded identity when no caller pane is available.
Optional cursor records the pane, last handled turn mark, herdr state_change_seq and declaration id,
and whether wait.py returned gone. A handled turn awaiting idle or done sets settled to 0. A silent
settlement stores its state_change_seq in settled, leaving seq for handled turns so a declaration
or first mark can still arrive. Otherwise settled is absent. A replacement starts with a fresh cursor.

Exit codes:
  0  started. JSON on stdout: name, agent, model, effort, mode, placement, space, workspace, why, tab, pane, home,
     branch, base, brief, reused_root_tab, reuse_skipped, handlers, still_running, settled, status, agy_trusted,
     recorded (["agents.json"]), hooks_live (true if the start marker arrived, false if the 20-second wait
     after launch ended without it, null if a dialog ended the wait before a marker appeared). A later marker still counts.
     integration (when missing or outdated): status ("missing" or "outdated"), install (the command, e.g.
     herdr integration install codex). For codex, trust the new entry in /hooks once.
     brief_steps (numbered and bulleted lines under ## Steps), assumptions (Assumption: lines throughout the brief),
     uncommitted (source git status --porcelain lines). If status fails, the worker still starts: uncommitted
     is null (unknown) and uncommitted_error gives the reason.
     gitignore_missing (true for an unignored worktree inside the main checkout, false outside it).
     If the main checkout is unknown or git check-ignore fails, gitignore_error gives the reason and
     gitignore_missing is false.
     Without --root, uncommitted is [] and gitignore_missing is false.
     steps ({pre-start, post-start}: name, kind, result: ok | failed | not run | sent with the start,
     error), task_sent and, when false, task_line; notice_config on the repository's first worker.
  2  a dialog is open on the worker's screen: the same plus "dialog". Nothing was answered; do not start it again.
     wait.py skips the opening dialog even when herdr shows the worker as idle.
  4  started and recorded, but the task was not sent (failed_step: a post-start step, or start.py stopped).
  1  missing SessionStart or Stop for codex or agy (run manage.py on). Only the selected agent is checked.
     If its hook file cannot be read, stderr names the file and the error. If a report event is not a list,
     correct the named key in that file and run manage.py on.
  1  failure (a usage error, a pre-start step, or a call inside a worker), the reason on stderr (including herdr's
     reason if it refuses an untrusted repository). Nothing is recorded; the message names what was left in place (worktree and branch, workspace, tab) and, for --replace,
     whether the tab it was to replace was already closed.
"""
import argparse
import contextlib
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
import agents
import agy_trust
import config
import dialogs
import git_cli
import herdr_cli
import metadata
import owners
import steps
import tabs
from start_location import (
    Failed,
    checked_out_base,
    close_if_labelled,
    home_branch,
    now_ms,
    place,
    recorded_tab,
    resolve_source,
    run,
    script,
)

NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
LAST_LINE = "Do not push or open a pull request."   # the closing paragraph's last sentence (finalize-brief.py)
RUNNING = ("working", "idle", "done")
MARKER_MS = 20000          # how long start.py waits for the start marker
STEP_WAIT_MS = 600000   # how long a post-start prompt step's turn may take
AGY_REPLACE_POLL_S = 0.5
AGY_REPLACE_TIMEOUT_S = 5
ROOT_ONLY = ("branch", "base", "existing", "path", "label")


def finalize(brief, a, home, read_only=False):
    """Finalize a copy during preflight or the actual brief after placement.

    A new beside-worker tab is read-only at preflight. After placement, the mode determines whether to pass
    --read-only, since a replacement may also belong to a beside-worker tab even in a directory without a branch.
    """
    args = [sys.executable, script("finalize-brief.py"), brief] + (["--read-only"] if read_only else [])
    if a.dir:
        args += ["--workdir", home]
    else:
        args += ["--worktree", home] + (["--branch", a.branch] if a.branch else [])
        args += ["--repository", a.repository] if a.repository else []
    args += ["--role", a.role] if a.role else []
    for path, reason in a.outside or []:
        args += ["--outside", path, reason]
    args += ["--name", a.name, f"--summary={a.summary}", "--agent", a.kind]
    return run(args)


def finalize_home(a, s):
    return finalize(a.brief, a, s.home, read_only=s.mode == "tab-of")


def hooks_registered(agent):
    """claude gets its report hooks through --settings; codex and agy only once `manage.py on` ran."""
    if agent == "claude":
        return True
    rc, out, err = run([sys.executable, os.path.join(HERE, "hooks", "manage.py"), "status",
                        "--agent", agent, "--skill-dir", os.path.dirname(HERE)])
    if rc:
        raise Failed(err)
    try:
        return json.loads(out)[agent]
    except (ValueError, KeyError, TypeError) as e:
        raise Failed(f"invalid hook status for {agent}: {e}") from e


def integration(agent):
    """Show how to install the selected agent's integration when herdr reports a problem."""
    target = "antigravity-cli" if agent == "agy" else agent
    try:
        result = subprocess.run(["herdr", "integration", "status"], capture_output=True, text=True,
                                timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode:
        return None
    return install_guide(target, result.stdout)


def install_guide(target, output):
    for line in output.splitlines():
        key, _, state = line.partition(":")
        if key.strip() == target and state.strip().startswith(("not installed", "outdated")):
            status = "missing" if state.strip().startswith("not installed") else "outdated"
            return {"status": status, "install": f"herdr integration install {target}"}
    return None


def marker_present(pane, timeout):
    try:
        return bool(metadata.tokens(pane, timeout=timeout).get("hpw_live"))
    except RuntimeError:
        return False  # herdr may be temporarily unavailable during launch


def wait_for_marker(entry, dialog=False):
    """Whether SessionStart marked the pane within HERDR_PW_MARKER_MS (default 20 s)."""
    deadline = entry["started_at"] + int(os.environ.get("HERDR_PW_MARKER_MS") or MARKER_MS)
    while True:
        remaining = 0.2 if dialog else max(0.1, (deadline - now_ms()) / 1000)
        if marker_present(entry["pane"], min(remaining, 5)):
            return True
        if dialog:
            return None
        left = deadline - now_ms()
        if left <= 0:
            return False
        time.sleep(min(0.2, left / 1000))


def parse(argv):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    p.add_argument("--summary", required=True, help="one line: what the worker is for")
    p.add_argument("--brief", required=True, help="the brief to finalize in place")
    p.add_argument("--agent", choices=agents.AGENTS, help="default: the config's defaultAgent")
    p.add_argument("--model")
    p.add_argument("--effort")
    p.add_argument("--arg", action="append", help="replaces the agent's configured args; write --arg=VALUE")
    p.add_argument("--role", help="the worker's role, written to the brief's Environment section")
    p.add_argument("--outside", nargs=2, action="append", metavar=("PATH", "REASON"),
                   help="absolute path outside the worktree the brief allows the worker to write in, and why (repeatable)")
    p.add_argument("--draft", metavar="FILE", help="a draft to delete once the brief is finalized")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--root", help="worktree mode: the checkout the worker starts from")
    mode.add_argument("--dir", help="work in DIR without a worktree; outside git, refuse overlap with a running owner")
    mode.add_argument("--tab-of", metavar="WORKER", help="a read-only tab in the owner's worktree or target folder outside git")
    mode.add_argument("--replace", action="store_true", help="a fresh tab in place of the recorded tab --name")
    p.add_argument("--branch")
    base = p.add_mutually_exclusive_group()
    base.add_argument("--base", help="the commit the new branch starts from (HEAD: ROOT's HEAD)")
    base.add_argument("--existing", action="store_true", help="check out an existing branch; base in the output is its tip at the start")
    p.add_argument("--path", help="the worktree path from the repository's convention")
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
        p.error("--branch, --base, --existing, --path and --label go with --root only")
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
    """Load the config; settle the agent, its model and effort, whether its hooks report."""
    try:
        s.cfg = config.load(config_root(a))
        for event in ("pre-start", "post-start"):   # read prompt files before anything is made
            steps.prepare(event, events_of(a, s, event))
    except (config.ConfigError, steps.StepFailed) as e:
        raise Failed(str(e)) from e
    s.agent = a.kind = a.agent or s.cfg["defaultAgent"]
    s.model = a.model or s.cfg["agents"][s.agent]["model"]
    s.effort = a.effort or s.cfg["agents"][s.agent]["effort"]
    if not hooks_registered(s.agent):
        raise Failed(f"{s.agent} report hooks are not registered. Run manage.py on.")


def check_name_free(name):
    """Failed when a herdr agent has the name: agents.json and the briefs go by it."""
    info, err = herdr_cli.call("agent", "get", name, timeout=120)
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
    a.repository = json.loads(out).get("root")
    if a.repository and a.path and not os.path.isabs(os.path.expanduser(a.path)):
        a.path = os.path.normpath(os.path.join(a.repository, a.path))
    check_name_kept(a.name)


def replace_blockers(status, entry):
    """Why a recorded worker must not be replaced (references/deliver.md, "Same session or a fresh one"): its agent's
    turn runs or waits on a dialog, it has a background task or pending report, or the user is looking at its tab."""
    tokens = entry.get("tokens", {})
    return ([f"its agent is {status}"] if status in herdr_cli.LIVE else []) \
        + (["its own background task runs"] if tokens.get("background") else []) \
        + (["its pane has an unreturned report"] if metadata.pending(entry, tokens) else []) \
        + (["the user is looking at its tab"] if entry["focused"] else [])


def replacement_status(name, tab, timeout=None):
    if timeout is None:
        info, err = herdr_cli.call("agent", "get", name, timeout=120)
    else:
        info, err = herdr_cli.call("agent", "get", name, timeout=timeout)
        if err == herdr_cli.UNAVAILABLE:
            return "working"   # could not confirm that the worker settled
    if err and err != "agent_not_found":   # not found: its agent exited
        raise Failed(f"cannot tell whether {name} is working (herdr: {err}); its tab {tab} was not closed")
    return ((info or {}).get("agent") or {}).get("agent_status")


def check_replaceable(a, clock=time):
    """Leave the tab open on refusal unless the user agreed to --force-replace."""
    entry = recorded_tab(a.name)
    status = replacement_status(a.name, entry["tab"])
    if entry.get("agent") == "agy" and status == "working" and not a.force_replace:
        # herdr can still show agy working briefly after its turn-end report.
        deadline = clock.monotonic() + AGY_REPLACE_TIMEOUT_S
        while status == "working" and (remaining := deadline - clock.monotonic()) > 0:
            clock.sleep(min(AGY_REPLACE_POLL_S, remaining))
            remaining = deadline - clock.monotonic()
            if remaining <= 0:
                break
            observed = replacement_status(a.name, entry["tab"], timeout=remaining)
            if clock.monotonic() > deadline:
                break
            status = observed
    if status != "working" and not a.force_replace:
        # A Stop hook can publish a background task as the turn settles, even on the first lookup.
        entry = recorded_tab(a.name)
        if entry.get("agent_status") in herdr_cli.LIVE:
            status = entry["agent_status"]   # another turn can begin while the user leaves the pane
    refuse_busy(a, entry, status)
    return entry


def refuse_busy(a, entry, status):
    tab = entry["tab"]
    blockers = replace_blockers(status, entry)
    if blockers and not a.force_replace:
        raise Failed(f"{a.name} is not replaced: {'; '.join(blockers)}, and its tab {tab} was not closed. "
                     "Wait for its report, or ask the user; once they agree, --force-replace replaces it anyway.")


def outside_git(folder):
    rc, _, err = git_cli.run(["rev-parse", "--git-dir"], cwd=folder)
    if rc is None:
        raise Failed(err)
    return rc != 0


def check_target_folder(directory, exclude=None):
    target = os.path.realpath(directory)
    if not outside_git(target):
        return
    for name, entry in tabs.read_all().items():
        if name == exclude or entry.get("mode") != "dir" or not entry.get("home"):
            continue
        home = os.path.realpath(entry["home"])
        if (owners.inside(target, home) or owners.inside(home, target)) and outside_git(home):
            _, error = herdr_cli.call("agent", "get", name, timeout=120)
            if error is None:
                message = f"{directory} overlaps worker {name}'s target folder {home}"
                if entry.get("orchestrator_pane") != os.environ.get("HERDR_PANE_ID"):
                    message += ", started by another session"
                raise Failed(message)


def precheck(a, cfg):
    """Everything that can fail before anything is made."""
    check_name_and_brief(a)
    if a.replace:   # the one mode that takes a live name: its own
        entry = check_replaceable(a)
        if entry.get("mode") == "dir":
            check_target_folder(entry["home"], exclude=a.name)
        return
    check_name_free(a.name)
    if a.tab_of:
        owner = tabs.get(a.tab_of)
        if owner and owner.get("mode") == "dir" and not outside_git(owner["home"]):
            raise Failed(f"{a.tab_of} works inside a repository without a worktree and cannot have read-only workers")
        return
    if a.dir:
        if not os.path.isdir(a.dir):
            raise Failed(f"--dir must be an existing directory: {a.dir}")
        check_target_folder(a.dir)
        return
    check_worktree_mode(a, cfg)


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
    if not a.dir and not a.repository:   # --replace and --tab-of have no root precheck
        a.repository = owners.main_checkout_of(s.home, owners.git_reader(timeout=60))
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
    if a.replace and a.old_tab.get("tab_missing"):
        s.replaced_closed = True
    elif old and old != s.pane["tab"]:
        s.replaced_closed = close_if_labelled(old, a.name)


def show_brief(pane, brief):
    # An alias such as cat=bat must not change the command.
    herdr_cli.call("pane", "run", pane, f"command cat {shlex.quote(brief)}", timeout=120)
    _, err = herdr_cli.call("pane", "wait-output", pane, "--match", LAST_LINE, "--source", "recent-unwrapped",
                            "--timeout", "15000", timeout=120)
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
    post = steps.prepare("post-start", events_of(a, s, "post-start"))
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
    s.old_entry = tabs.get(a.name)
    tabs.record({"name": a.name, "agent": s.agent, "model": s.model, "effort": s.effort, "mode": s.mode,
                 "pane": s.pane["pane"], "tab": s.pane["tab"],
                 "placement": s.placed.get("placement"), "root": a.root or s.placed.get("root"), "home": s.home,
                 "started_at": now_ms(), **tabs.orchestrator(s.old_entry if a.replace else None)})
    s.tab_recorded = True


def herdr_agent_start(name, agent, pane, argv):
    """(herdr's result, error) of `herdr agent start`, asked again while herdr finds the pane busy."""
    for attempt in range(4):
        tabs.update(name, started_at=now_ms())
        result, err = herdr_cli.call("agent", "start", name, "--kind", agent, "--pane", pane, "--timeout", "20000",
                                     "--", *argv, timeout=120)
        if err != "agent_pane_busy":
            return result, err
        if attempt < 3:
            time.sleep(1)
    raise Failed("herdr kept answering agent_pane_busy; the worker's tab shows:\n"
                 + herdr_cli.pane_text(pane, lines=20))


def name_running_agent(name, pane):
    """(status, dialog screen or None) after `agent start` timed out or lost the name; Failed when no agent runs."""
    # herdr names the agent only when the turn ends: name it here
    info, _ = herdr_cli.call("pane", "get", pane, timeout=120)
    status = ((info or {}).get("pane") or {}).get("agent_status")
    if status in RUNNING + ("blocked", "unknown"):   # unknown: an agent is there, its state not yet read
        _, err = herdr_cli.call("agent", "rename", pane, name, timeout=120)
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
    if err in ("timeout", "agent_name_not_found"):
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
    prepared = steps.prepare("post-start", post)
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
    opts = steps.Options(STEP_WAIT_MS, wait_last=True, first_sent_at=first_sent, take_reports=True, reserved=True,
                         results=s.steps["post-start"])   # filled as steps run: an interrupt still reports them
    _, s.failed_step = steps.run_event(worker(a, s), "post-start", post, opts)
    if not s.failed_step:
        send_task(a, s)


def launch(a, s, argv):
    record_tab(a, s)
    s.sent_at = steps.now_ms()
    s.status, s.dialog = start_agent(a, s.agent, s.pane["pane"], argv)
    if s.dialog is None:
        s.dialog = visible_dialog(s.pane["pane"])
    s.hooks_live = wait_for_marker(tabs.get(a.name), dialog=s.dialog is not None)
    s.recorded = ["agents.json"]


def start(a, s):
    """Make the worker, step by step; s keeps what each step made, for report and roll_back."""
    set_up_agent(a, s)
    precheck(a, s.cfg)
    s.base, s.start = resolve_source(a) if a.root else (None, None)
    uncommitted, status_error = source_changes(a.root) if a.root else ([], None)
    prepare_home(a, s)
    if a.existing:
        s.base = checked_out_base(s.home)
    s.facts = start_facts(a, s.home, uncommitted)
    if status_error:
        s.facts["uncommitted_error"] = status_error
    pre_start(a, s)
    s.pane = open_tab(a, s, reuse_root=bool(a.root or a.replace))
    s.made.append(f"tab {s.pane['tab']}")
    close_replaced(a, s)
    show_brief(s.pane["pane"], a.brief)
    argv = agent_command(a, s)
    # The first post-start prompt can run in agent start, before run_event is called.
    reserve = events_of(a, s, "post-start")
    with tabs.report_turn(a.name, step=True) if reserve else contextlib.nullcontext():
        launch(a, s, argv)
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
        was_closed = s.replaced_closed or (a.old_tab or {}).get("tab_missing")
        print(f"The worker it was to replace: its tab {(a.old_tab or tabs.get(a.name) or {}).get('tab')} "
              + ("was already closed, so its session no longer runs." if was_closed else "was not closed."),
              file=sys.stderr)


def brief_facts(lines):
    items, assumptions = [], []
    in_steps = False
    fence = None
    for line in lines:
        text = line.strip()
        if fence:
            if text.startswith(fence) and not text.strip(fence[0]):
                fence = None
            continue
        marker = re.match(r"`{3,}|~{3,}", text)
        if marker and (text.startswith("~") or "`" not in text[marker.end():]):
            fence = marker[0]
            continue
        if re.match(r"^#{1,2}\s", text):
            in_steps = text == "## Steps"
        bullet = re.match(r"(?:[0-9]+[.)]|[-+*])\s+", text)
        if in_steps and bullet:
            items.append(text)
        assumption = text[bullet.end():] if bullet else text
        if assumption.startswith("Assumption:"):
            assumptions.append(assumption)
    return items, assumptions


def source_changes(root):
    """Capture changes before creating the worktree adds its own untracked directory."""
    # The first column of porcelain status can be a space. Keep it intact.
    args = ["-c", "core.quotePath=true", "-C", root, "status", "--porcelain"]
    rc, out, err = git_cli.run(args, raw_status=True)
    if rc is None:
        return None, err
    if rc != 0:
        return None, err.strip() or f"git status exited with {rc}"
    return out.splitlines(), None


def start_facts(a, home, uncommitted):
    with open(a.brief, encoding="utf-8") as brief:
        items, assumptions = brief_facts(brief)
    facts = {"brief_steps": items, "assumptions": assumptions, "uncommitted": uncommitted, "gitignore_missing": False}
    if not a.root:
        return facts
    if not a.repository:
        facts["gitignore_error"] = "cannot locate the main checkout for git check-ignore"
        return facts
    main = os.path.realpath(a.repository)
    target = os.path.realpath(home)
    if os.path.commonpath([main, target]) != main:
        return facts   # outside the checkout, so no ignore rule is needed
    rc, _, error = git_cli.run(["check-ignore", "-q", "--", target], cwd=main)
    if rc in (0, 1):
        facts["gitignore_missing"] = rc == 1
    else:
        facts["gitignore_error"] = error.strip() or f"git check-ignore exited with {rc}"
    return facts


def report_extras(out, s):
    """Add failure details or integration guidance and return the corresponding exit code."""
    for key, value in (("failed_step", s.failed_step), ("task_line", None if s.task_sent else s.task_line),
                       ("notice_config", s.notice)):
        if value:
            out[key] = value
    if s.dialog is not None:
        out["dialog"] = s.dialog
    elif s.failed_step:
        return 4
    if guide := integration(s.agent):
        out["integration"] = guide
    return 2 if s.dialog is not None else 0


def report(a, s):
    """Print the start's JSON object; the exit code: 2 while a dialog holds the start, 4 when the task was not sent
    after the post-start steps, else 0."""
    out = {"name": a.name, "agent": s.agent, "model": s.model, "effort": s.effort, "mode": s.mode,
           "placement": s.placed["placement"], "space": s.placed.get("space"), "workspace": s.placed["workspace"],
           "why": s.placed.get("why"), "tab": s.pane["tab"], "pane": s.pane["pane"], "home": s.home,
           "branch": a.branch, "base": s.base, "brief": a.brief,
           **{k: s.pane.get(k) for k in ("reused_root_tab", "reuse_skipped", "handlers", "still_running", "settled")},
           "status": s.status, "agy_trusted": s.trusted, "recorded": s.recorded,
           "hooks_live": s.hooks_live,
           **s.facts, "steps": s.steps, "task_sent": s.task_sent}
    code = report_extras(out, s)
    print(json.dumps(out, ensure_ascii=False))
    return code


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
              "result reply instead.", file=sys.stderr)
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


def line_of(text):
    return text.replace("\n", " ").replace("\t", " ")


if __name__ == "__main__":
    sys.exit(main())
