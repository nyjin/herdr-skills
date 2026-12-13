"""Run one event's steps (config.py) for a worker, one at a time and in order, and deliver text to a worker.

A `run` step runs with sh -c in the worker's directory, with HERDR_PW_WORKER, HERDR_PW_BRANCH, HERDR_PW_ROOT (the main
checkout) and HERDR_PW_AGENT set; a non-zero exit fails it. A `prompt` step is delivered like send.py --text and, when
another step or the caller's next message follows, waited for until its turn ends. Every prompt is filled from the
params ({{key}}) before the first step runs.
"""
import collections
import glob
import json
import os
import re
import subprocess
import time

import config
import dialogs
import herdr_cli
import tabs
import wait

RUNNING = ("working", "idle", "done", "blocked")
PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")
POLL_S = 0.5
GONE_AFTER = wait.GONE_AFTER
HOOKLESS_QUIET_MS = 120000   # a worker without live reports that never turned working: its turn counts as ended
NORMAL_ENDS = ("NO_TOOL_CALL",)   # agy reports how every turn ended; this one is a turn that simply finished

Worker = collections.namedtuple("Worker", "name dir branch root agent")
Options = collections.namedtuple("Options", "wait_ms params wait_last agent_runs first_sent_at take_reports results",
                                 defaults=((), False, True, None, False, None))


class StepFailed(Exception):
    pass


class Refused(StepFailed):
    def __init__(self, reason, prompt):
        super().__init__(f"refused: a dialog is open ({prompt})" if prompt else "refused: the worker is blocked")
        self.reason, self.prompt = reason, prompt


def now_ms():
    return int(time.time() * 1000)


def recorded_agent(entry, directory):
    """The agent agents.json records for the worker in that directory: a name may be another repository's worker."""
    same = entry.get("home") and os.path.realpath(entry["home"]) == os.path.realpath(directory)
    return entry.get("agent") or "" if same else ""


def worker_of(name, directory=None, agent=None):
    """The worker `name` as recorded in agents.json; `directory` and `agent` replace what is recorded."""
    entry = tabs.get(name) or {}
    directory = directory or entry.get("home")
    if not directory:
        raise StepFailed(f"no worker named {name} is recorded in {tabs.registry_path()}: pass its directory")
    p = subprocess.run(["git", "-C", directory, "symbolic-ref", "--short", "-q", "HEAD"], capture_output=True,
                       text=True)
    return Worker(name, directory, p.stdout.strip() if p.returncode == 0 else "",
                  config.main_checkout(directory) or "", agent or recorded_agent(entry, directory))


def fill(text, params):
    for key, value in params.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def prompt_text(event, step):
    if "prompt" in step:
        return step["prompt"]
    try:
        with open(step["prompt_file"], encoding="utf-8") as f:
            return f.read().strip()
    except OSError as e:
        raise StepFailed(f"{event}: cannot read {step['prompt_file']}: {e}") from e


def prepare(event, steps, params):
    """[(step, kind, text)], every prompt read and filled; StepFailed before anything is sent."""
    out = []
    for step in steps:
        if "run" in step:
            out.append((step, "run", step["run"]))
            continue
        text = fill(prompt_text(event, step), params)
        left = sorted(set(PLACEHOLDER.findall(text)))
        if left:
            raise StepFailed(f"{event}: no --param for {', '.join(left)} (step {label(event, step, out)})")
        out.append((step, "prompt", text))
    return out


def label(event, step, before):
    return step.get("name") or f"{event}[{len(before)}]"


def status_of(name):
    """(herdr's agent_status, pane) for the worker; StepFailed when herdr does not answer."""
    info, err = herdr_cli.call("agent", "get", name)
    if err:
        raise StepFailed(f"herdr agent get {name} failed: {err}")
    agent = (info or {}).get("agent") or {}
    return agent.get("agent_status"), agent.get("pane_id")


def deliver(name, text, wait_ms):
    """Send text to the worker. Returns (status before, refusal or None, dialog line or None, when it was sent in ms);
    a refusal ("blocked" or "dialog") sends nothing. A working worker is waited for up to wait_ms, then sent to."""
    status, pane = status_of(name)
    if status == "blocked":
        return status, "blocked", None, None
    if status == "working":   # a dialog ends the wait too: the screen is read next
        herdr_cli.call("agent", "wait", name, "--until", "idle", "--until", "done", "--until", "blocked",
                       "--timeout", str(wait_ms), timeout=wait_ms / 1000 + 30)
    prompt = dialogs.open_dialog(herdr_cli.pane_text(pane)) if pane else None
    if prompt:
        return status, "dialog", prompt, None
    sent_at = now_ms()   # after the wait: the turn that was running reports before this
    _, err = herdr_cli.call("agent", "prompt", name, text)
    if err == "agent_blocked":
        return status, "blocked", None, None
    if err:
        raise StepFailed(f"herdr agent prompt {name} failed: {err}")
    return status, None, None, sent_at


def read_event(path):
    """(mtime in ms, event) of an event file, or None when it cannot be read."""
    try:
        mtime = os.path.getmtime(path) * 1000
        with open(path, encoding="utf-8") as f:
            return mtime, json.load(f)
    except (OSError, ValueError):
        return None


def named(event, name):
    return isinstance(event, dict) and event.get("name") == name


def event_files(name):
    """[(mtime in ms, path, event)] of the worker's turn-end reports, read by wait.py or not."""
    events = os.path.join(tabs.data_dir(), "events")
    found = []
    for path in (glob.glob(os.path.join(events, f"{glob.escape(name)}-*.json"))
                 + glob.glob(os.path.join(events, "seen", f"{glob.escape(name)}-*.json"))):
        mtime, event = read_event(path) or (0, None)
        if named(event, name):
            found.append((mtime, path, event))
    return found


def turn_event(name, since_ms):
    """(path, event) of the worker's first turn-end report written since since_ms, else None."""
    found = [f for f in event_files(name) if f[0] >= since_ms]
    return min(found, key=lambda f: f[0])[1:] if found else None


def judged(event):
    """None when the turn ended normally; else why the step failed."""
    if event.get("kind") == "question":
        return f"the worker asked a question: {event.get('excerpt')}"
    if event.get("kind") == "stopped" and event.get("reason") not in (None, *NORMAL_ENDS):
        return f"its turn stopped: {event['reason']}"
    return None


class Turn:
    """herdr's view of a turn for a worker whose reports are not live."""

    def __init__(self, since_ms, take_report):
        self.since, self.take, self.worked, self.errors = since_ms, take_report, False, 0

    def ended(self, status, err):
        """True when the turn ended; a string when the step failed; None while it runs."""
        if err:
            self.errors += err != herdr_cli.UNAVAILABLE
            return "its agent is gone" if self.errors >= GONE_AFTER else None
        self.errors = 0
        if status == "blocked":
            return "it waits for an approval or a dialog"
        self.worked = self.worked or status == "working"
        quiet = status in ("idle", "done")
        return True if quiet and (self.worked or now_ms() - self.since > HOOKLESS_QUIET_MS) else None


def take(path):
    """Keep a step's own report from wait.py: it is not the worker's report to the orchestrator."""
    if os.path.basename(os.path.dirname(path)) != "seen":
        wait.mark_seen(path)


def reported(found, take_report):
    """The outcome of a turn whose report came: True, or why the step failed."""
    if take_report:
        take(found[0])
    return judged(found[1]) or True


def reports_come(name):
    """Whether the turn's end will come as a report: live hooks, and no background task holding the report back."""
    tab = tabs.get(name) or {}
    return not wait.hooks_dead(tab) and not tab.get("background")


def turn_outcome(name, turn):
    """What one poll tells of the turn: None while it runs, True when it ended normally, or why the step failed."""
    found = turn_event(name, turn.since)
    if found:
        return reported(found, turn.take)
    info, err = herdr_cli.call("agent", "get", name)
    ended = turn.ended(((info or {}).get("agent") or {}).get("agent_status"), err)
    if ended is True and reports_come(name):
        return None   # the turn ends with its report, not with herdr's status
    return ended


def wait_turn(name, since_ms, timeout_ms, take_report=True):
    """None once the turn begun at since_ms ends normally, else why the step failed. take_report: move the turn's
    report out of wait.py's way."""
    deadline, turn = now_ms() + timeout_ms, Turn(since_ms, take_report)
    while True:
        outcome = turn_outcome(name, turn)
        if outcome is not None:
            return None if outcome is True else outcome
        if now_ms() >= deadline:
            return f"its turn did not end within {timeout_ms // 1000} s"
        time.sleep(POLL_S)


def step_env(worker):
    return dict(os.environ, HERDR_PW_WORKER=worker.name, HERDR_PW_BRANCH=worker.branch, HERDR_PW_ROOT=worker.root,
                HERDR_PW_AGENT=worker.agent)


def run_command(worker, command):
    try:
        p = subprocess.run(["sh", "-c", command], cwd=worker.dir, env=step_env(worker), capture_output=True,
                           text=True)
    except OSError as e:   # the worker's directory is gone
        return str(e)
    if p.returncode != 0:
        tail = (p.stderr.strip() or p.stdout.strip())[-500:]
        return f"exit {p.returncode}" + (f": {tail}" if tail else "")
    return None


def send_prompt(worker, text, wait_ms):
    """When the prompt went out (ms); Refused when the worker refused it."""
    _, refusal, prompt, sent_at = deliver(worker.name, text, wait_ms)
    if refusal:
        raise Refused(refusal, prompt)
    return sent_at


def prompt_step(worker, i, prepared, opts):
    since = (opts.first_sent_at if i == 0 else None) or send_prompt(worker, prepared[i][2], opts.wait_ms)
    waits = opts.wait_last or i < len(prepared) - 1
    return wait_turn(worker.name, since, opts.wait_ms, opts.take_reports) if waits else None


def run_step(worker, i, prepared, opts):
    """None, or {error, and reason and dialog for a refusal}: why step i failed."""
    try:
        run = prepared[i][1] == "run"
        error = run_command(worker, prepared[i][2]) if run else prompt_step(worker, i, prepared, opts)
    except Refused as e:
        return {"error": str(e), "reason": e.reason, **({"dialog": e.prompt} if e.prompt else {})}
    except StepFailed as e:
        error = str(e)
    return {"error": error} if error else None


def run_event(worker, event, steps, opts):
    """[{name, kind, result: ok | skipped | failed, error?}] up to the first failure, and the failed entry or None."""
    prepared = prepare(event, steps, dict(opts.params))
    results = [] if opts.results is None else opts.results   # a caller's list sees each step as it ends
    for i, (step, kind, _) in enumerate(prepared):
        entry = {"name": label(event, step, results), "kind": kind}
        results.append(entry)
        if kind == "prompt" and not opts.agent_runs:
            entry.update(result="skipped", error="the worker's agent is not running")
            continue
        failure = run_step(worker, i, prepared, opts)
        entry["result"] = "failed" if failure else "ok"
        if failure:
            entry.update(failure)
            return results, entry
    return results, None
