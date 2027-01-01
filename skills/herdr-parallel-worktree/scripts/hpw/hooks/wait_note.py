"""Remind a Claude orchestrator to resume waiting at turn end."""
import os

from hpw.adapters import herdr_cli
from hpw.hooks.route import CONTROL, enabled, program_at, shell_tokens
from hpw.state import metadata


def is_wait(segment):
    i = program_at(segment)
    if i is None:
        return False
    program = os.path.basename(segment[i])
    args = segment[i + 1:]
    if program.startswith("python"):
        program = os.path.basename(next((arg for arg in args if not arg.startswith("-")), ""))
    elif program == "uv":
        if "--script" not in args[:-1]:
            return False
        program = os.path.basename(args[args.index("--script") + 1])
    return program == "wait.py"


def runs_wait(command):
    """Recognize wait.py as the command or the script passed to Python or uv --script."""
    segment = []
    for word in (shell_tokens(command) or []) + [";"]:
        if not CONTROL.match(word):
            segment.append(word)
            continue
        if is_wait(segment):
            return True
        segment = []
    return False


def needs_wait(tab):
    return tab["agent_status"] in herdr_cli.LIVE or metadata.pending(tab, tab["tokens"])


def note(workers, pane):
    names = [name for name, tab in sorted(workers.items())
             if tab["orchestrator_pane"] == pane and needs_wait(tab)]
    if not names:
        return None
    text = (f"Workers: {', '.join(names)}. No wait.py is running. "
            "If you just asked the user whether to keep waiting or the user said to stop waiting, "
            "end the turn as it is. Otherwise start wait.py in the background without --name.")
    return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": text}}


def output(event, pane):
    if not pane or event.get("stop_hook_active") or not enabled():
        return None
    tasks = event.get("background_tasks")
    if not isinstance(tasks, list) or any(task.get("status") == "running" and runs_wait(task.get("command", ""))
                                          for task in tasks):
        return None
    try:
        return note(metadata.live(timeout=2), pane)
    except RuntimeError:
        return None
