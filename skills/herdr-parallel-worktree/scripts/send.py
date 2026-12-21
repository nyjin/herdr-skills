#!/usr/bin/env python3
"""Send work to a running worker, or run one of its events' steps (config.py).

Usage:
  send.py --name N (--text T | --file PATH) [--wait-ms 600000]
  send.py --name N --event pause|resume|pre-cleanup|pre-start [--param K=V]... [--dir DIR] [--agent A]
          [--wait-ms 600000]

--text sends T; --file sends "[N] Follow-up: read PATH and follow it.". A blocked worker or a dialog on its screen is
refused; a working one is waited for up to --wait-ms, then sent to either way. Prints {"sent", "bytes", "arrives_as"
("pasted" for a newline or over 800 characters, else "plain"), "status_before", "receiver_context_tokens" (from its
newest turn-end event, or null)}, plus "reason" ("blocked" or "dialog") and "dialog" on a refusal.

--event runs that event's steps from the config of the worker's repository, in DIR (default: N's home in agents.json),
each {{key}} in a prompt filled from --param; A (default: agents.json's, for that home) is its HERDR_PW_AGENT. A prompt step's turn is waited for (up to --wait-ms) before the next step;
pre-cleanup also waits after the last, takes its steps' reports from wait.py, and skips prompt steps while N's agent
is not running there. pre-start (run steps only) is for a worktree the reopen procedure recreated. Prints {"event",
"steps": [{name, kind, result: ok | skipped | failed, error, reason, dialog}], "failed": the failed step's name or
null}; the first failure ends the event.

Exit codes:
  0  sent, or every step completed (including skipped steps).
  3  refused (a prompt step's too), with JSON describing the refusal.
  1  with JSON on stdout: an event step failed; "failed" names it and that step's "error" says why.
     With nothing on stdout: nothing was sent or no event step ran; stderr says why.
  2  invalid CLI arguments.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import config  # noqa: E402
import steps  # noqa: E402
import tabs  # noqa: E402

PLAIN_LIMIT = 800


def refuse(out, reason, name, prompt=None):
    out.update(reason=reason, **({"dialog": prompt} if prompt else {}))
    print(json.dumps(out))
    what = f"a dialog is open ({prompt})" if prompt else "it is blocked on a dialog"
    print(f"{name}: {what}: nothing was sent", file=sys.stderr)
    return 3


def params_of(given):
    params = {}
    for param in given or []:
        key, sep, value = param.partition("=")
        if not sep or not key:
            raise steps.StepFailed(f"--param must be KEY=VALUE: {param}")
        params[key] = value
    return params


def agent_runs_in(name, directory):
    """Whether herdr runs the worker's agent, in the directory the event is for."""
    home = (tabs.get(name) or {}).get("home")
    if home and os.path.realpath(home) != os.path.realpath(directory):
        return False
    try:
        status, _ = steps.status_of(name)
    except steps.StepFailed:
        return False
    return status in steps.RUNNING


def event_steps(worker, event):
    try:
        return config.load(worker.dir)["events"][event]
    except config.ConfigError as e:
        raise steps.StepFailed(str(e)) from e


def event_options(a, worker):
    """pre-cleanup waits for its last prompt's turn (the worktree goes next) and skips prompts without an agent."""
    if a.event != "pre-cleanup":
        return steps.Options(a.wait_ms, params_of(a.param))
    return steps.Options(a.wait_ms, params_of(a.param), wait_last=True, take_reports=True,
                         agent_runs=agent_runs_in(a.name, worker.dir))


def run_event(a):
    worker = steps.worker_of(a.name, a.dir and os.path.abspath(a.dir), a.agent)
    results, failed = steps.run_event(worker, a.event, event_steps(worker, a.event), event_options(a, worker))
    print(json.dumps({"event": a.event, "steps": results, "failed": failed and failed["name"]}, ensure_ascii=False))
    if failed:
        print(f"{a.event}: step {failed['name']} failed: {failed['error']}", file=sys.stderr)
    return 3 if failed and failed.get("reason") else 1 if failed else 0


def text_of(a):
    if a.text is not None:
        return a.text
    if not os.path.isfile(a.file):
        raise steps.StepFailed(f"file not found: {a.file}")
    return f"[{a.name}] Follow-up: read {os.path.abspath(a.file)} and follow it."


def send_text(a):
    text = text_of(a)
    if not text.strip():
        raise steps.StepFailed("nothing to send: the text is empty")
    out = {"sent": False, "bytes": len(text.encode("utf-8")),
           "arrives_as": "pasted" if "\n" in text or len(text) > PLAIN_LIMIT else "plain",
           "status_before": None, "receiver_context_tokens": context_tokens(a.name)}
    out["status_before"], refusal, prompt, _ = steps.deliver(a.name, text, a.wait_ms)
    if refusal:
        return refuse(out, refusal, a.name, prompt)
    out["sent"] = True
    print(json.dumps(out))
    return 0


def context_tokens(name):
    """The worker's context size from its newest turn-end event, read or not; None when it has none."""
    found = steps.event_files(name)
    return max(found, key=lambda f: f[0])[2].get("context_tokens") if found else None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--text")
    what.add_argument("--file", metavar="PATH")
    what.add_argument("--event", choices=("pause", "resume", "pre-cleanup", "pre-start"))
    p.add_argument("--param", action="append", metavar="KEY=VALUE")
    p.add_argument("--dir", metavar="DIR", help="with --event: the directory its steps run in")
    p.add_argument("--agent", choices=config.AGENTS, help="with --event: the worker's agent")
    p.add_argument("--wait-ms", type=int, default=600000)
    a = p.parse_args(argv)
    event_only = a.param or a.dir or a.agent
    if event_only and not a.event:
        p.error("--param, --dir and --agent go with --event")
    try:
        return run_event(a) if a.event else send_text(a)
    except steps.StepFailed as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
