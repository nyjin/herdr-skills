"""Run one event's steps (config.py) for a worker, one at a time and in order, and deliver text to a worker.

A `run` step runs with sh -c in the worker's directory, with HERDR_PW_WORKER, HERDR_PW_BRANCH, HERDR_PW_ROOT (the main
checkout) and HERDR_PW_AGENT set; a non-zero exit fails it. A `prompt` step is delivered like send.py --text and, when
another step or the caller's next message follows, waited for until its turn ends. Prompt files are read before
the first step runs.
"""
import collections
import contextlib
import os
import subprocess
import time

import dialogs
import herdr_cli
import metadata
import tabs
import wait

RUNNING = ("working", "idle", "done", "blocked")
POLL_S = 0.5
GONE_AFTER = 3
HOOKLESS_QUIET_MS = 120000   # a worker without live reports that never turned working: its turn counts as ended

Worker = collections.namedtuple("Worker", "name dir branch root agent")
Options = collections.namedtuple("Options", "wait_ms wait_last agent_runs first_sent_at take_reports results reserved",
                                 defaults=(False, lambda: True, None, False, None, False))


class StepFailed(Exception):
    pass


class Refused(StepFailed):
    def __init__(self, reason, prompt):
        super().__init__(f"refused: a dialog is open ({prompt})" if prompt else "refused: the worker is blocked")
        self.reason, self.prompt = reason, prompt


def now_ms():
    return time.monotonic_ns() // 1_000_000


def prompt_text(event, step):
    if "prompt" in step:
        return step["prompt"]
    try:
        with open(step["prompt_file"], encoding="utf-8") as f:
            return f.read().strip()
    except (OSError, UnicodeError) as e:
        raise StepFailed(f"{event}: cannot read {step['prompt_file']}: {e}") from e


def prepare(event, steps):
    """[(step, kind, text)], every prompt read before anything is sent."""
    return [(step, "run", step["run"]) if "run" in step else (step, "prompt", prompt_text(event, step))
            for step in steps]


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


def judged(report):
    """True on success, or the reason to stop the step sequence."""
    if report["kind"] == "question":
        return f"the worker asked a question: {report.get('reply') or 'see its session'}"
    if report.get("reason"):
        return f"its turn stopped: {report['reason']}"
    return True


class Turn:
    """herdr's view of a turn for a worker without a declaration."""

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


def turn_outcome(name, turn):
    """Step prompts can finish without declaring a task result."""
    info, err = herdr_cli.call("agent", "get", name)
    agent = (info or {}).get("agent") or {}
    status = agent.get("agent_status")
    ended = turn.ended(status, err)
    if err or status not in ("idle", "done"):
        return ended
    if not agent.get("pane_id"):
        return "herdr did not report the worker pane"
    try:
        return settled_outcome(name, agent, turn, ended)
    except RuntimeError as error:
        return str(error)


def settled_outcome(name, agent, turn, ended):
    """An explicit report wins. A background task can keep a quiet worker busy."""
    tab = tabs.get(name) or {"name": name, "agent": agent.get("agent") or "claude"}
    pane = metadata.pane(agent["pane_id"])
    if pane.get("agent_status") not in ("idle", "done"):
        return None
    tokens = pane["tokens"]
    pending = metadata.pending(tab, tokens)
    if tokens.get("background"):
        return None
    reserved = turn.take and tab.get("pane") == agent["pane_id"]
    cursor = wait.cursor_for(tab) if reserved else {}
    cursor.pop("settling", None)
    cursor.pop("settled", None)
    cursor.update(mark=int(tokens.get("mark", 0)), seq=agent.get("state_change_seq", 0))
    if pending and int(metadata.sequence(pending)) >= turn.since * 1000:
        if reserved:
            report = wait.deliver(tab, pane, cursor, pending)
            return judged(report) if report else None
        report = wait.report_for(tab, pane, pending)
        if turn.take:
            metadata.consume(agent["pane_id"], pending)
        return judged(report)
    if reserved and ended and cursor["mark"] >= turn.since * 1000:
        return wait.advance(tab, cursor, ended)
    return ended


def wait_turn(name, since_ms, timeout_ms, take_report=True):
    """None once the turn begun at since_ms ends normally, else why the step failed. take_report
    clears its declaration on the pane."""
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
                           text=True, check=False)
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
    since = opts.first_sent_at if i == 0 else None
    reserve = opts.take_reports and not opts.reserved
    with tabs.report_turn(worker.name, step=True) if reserve else contextlib.nullcontext():
        since = since or send_prompt(worker, prepared[i][2], opts.wait_ms)
        waits = opts.wait_last or i < len(prepared) - 1
        return wait_turn(worker.name, since, opts.wait_ms, opts.take_reports) if waits else None


def step_result(worker, index, prepared, opts):
    """Decide whether a prompt can run inside the same failure boundary as the prompt itself.

    An agent which has exited is a normal reason to skip a prompt. An unavailable server
    cannot establish that the agent exited. Let that StepFailed halt the event before
    the next step runs or a cleanup caller proceeds with removal.
    """
    _, kind, command = prepared[index]
    try:
        if kind == "run":
            error = run_command(worker, command)
        elif opts.agent_runs():
            error = prompt_step(worker, index, prepared, opts)
        else:
            return {"result": "skipped", "error": "the worker's agent is not running"}
    except Refused as e:
        return {"result": "failed", "error": str(e), "reason": e.reason, **({"dialog": e.prompt} if e.prompt else {})}
    except StepFailed as e:
        error = str(e)
    return {"result": "failed", "error": error} if error else {"result": "ok"}


def run_event(worker, event, steps, opts):
    """[{name, kind, result: ok | skipped | failed, error?}] up to the first failure, and the failed entry or None."""
    prepared = prepare(event, steps)
    results = [] if opts.results is None else opts.results   # a caller's list sees each step as it ends
    for i, (step, kind, _) in enumerate(prepared):
        entry = {"name": label(event, step, results), "kind": kind}
        results.append(entry)
        entry.update(step_result(worker, i, prepared, opts))
        if entry["result"] == "failed":
            return results, entry
    return results, None
