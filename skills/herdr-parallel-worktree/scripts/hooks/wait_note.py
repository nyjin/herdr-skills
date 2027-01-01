"""Remind a Claude orchestrator to resume waiting at turn end."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import herdr_cli
import metadata
import tabs
from route import CONTROL, enabled, program_at, shell_tokens


def is_wait(segment):
    i = program_at(segment)
    if i is None:
        return False
    program = os.path.basename(segment[i])
    if program.startswith("python"):
        program = os.path.basename(next((arg for arg in segment[i + 1:] if not arg.startswith("-")), ""))
    return program == "wait.py"


def runs_wait(command):
    """Recognize wait.py as the command or the script passed to Python."""
    segment = []
    for word in (shell_tokens(command) or []) + [";"]:
        if not CONTROL.match(word):
            segment.append(word)
            continue
        if is_wait(segment):
            return True
        segment = []
    return False


def needs_wait(tab, info):
    return info.get("agent_status") in herdr_cli.LIVE or metadata.pending(tab, info["tokens"])


def note(workers, panes):
    names = [name for name, tab in sorted(workers.items())
             if tab["pane"] in panes and needs_wait(tab, panes[tab["pane"]])]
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
    workers = {name: tab for name, tab in tabs.read_all().items()
               if isinstance(tab, dict) and tab.get("orchestrator_pane") == pane and tab.get("pane")}
    panes = metadata.open_panes({tab["pane"] for tab in workers.values()})
    return note(workers, panes)
