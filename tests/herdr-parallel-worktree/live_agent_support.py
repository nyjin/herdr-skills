"""Shared transport and reporting for real-herdr acceptance checks."""
import json
import os
import subprocess
import time

import live_readonly as readonly
from skill_paths import SCRIPT, SKILL_DIR

# isort: split
from hpw import commands
from hpw.state import dialogs

SCRIPTS = os.path.join(SKILL_DIR, "scripts")

TURN_MS = 600000
DIALOG_S = 600    # how long the user has to answer a dialog
MARKER_S = 20     # how long this live check polls for a marker after the user answers

results = []
dialog_seconds = [0.0]   # time spent waiting for the user at dialogs, which L8's timing leaves out


def check(cid, agent, desc, status, detail=""):
    results.append(status)
    print(f"{status:5} {cid} {agent}: {desc}" + (f"  ({detail})" if detail else ""), flush=True)


def run(cmd, env, timeout=None):
    p = subprocess.run(cmd, check=False, capture_output=True, text=True, env=env, timeout=timeout)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def script(env, name, *args, timeout=None):
    rc, out, err = run([*SCRIPT, os.path.join(SCRIPTS, name), *args], env, timeout)
    try:
        data = json.loads(out) if out else None
    except ValueError:
        data = None
    return rc, data, err


def visible(env, pane):
    _, text, _ = run(["herdr", "pane", "read", pane, "--source", "visible", "--lines", "40"], env)
    return text


def dialog_open(env, worker):
    """Whether herdr shows the worker `blocked` or scripts/hpw/state/dialogs.py finds a dialog on its screen."""
    _, out, _ = run(["herdr", "agent", "get", worker["name"]], env)
    try:
        status = ((json.loads(out).get("result") or {}).get("agent") or {}).get("agent_status")
    except (ValueError, AttributeError):
        status = None
    return status == "blocked" or bool(dialogs.open_dialog(visible(env, worker["pane"])))


def answered_by_user(env, worker, screen):
    """Print where the dialog on the worker's screen is, and whether the user answered it within DIALOG_S."""
    print(f"      {worker['agent']}: answer the dialog in tab {worker.get('tab')} (waiting up to {DIALOG_S // 60} "
          f"min):\n{(screen or '')[-600:]}", flush=True)
    began = time.time()
    try:
        while time.time() < began + DIALOG_S:
            if not dialog_open(env, worker):
                return True
            time.sleep(3)
        return False
    finally:
        dialog_seconds[0] += time.time() - began


def wait(env, worker):
    """wait.py's next event; an approval (herdr shows a dialog) waits for the user, then waits again."""
    while True:
        _, out, _ = script(env, "wait.py", "--name", worker["name"], "--timeout-ms", str(TURN_MS),
                           timeout=TURN_MS / 1000 + 60)
        out = out or {"kind": "error"}
        if out.get("kind") != "approval" or not answered_by_user(env, worker, out.get("screen")):
            return out


def delivered(out):
    """send.py sent the text or the finalized file pointer."""
    return bool((out or {}).get("sent") or (out or {}).get("event"))


def send(env, worker, *what):
    """Whether send.py sent it (or ran an event's steps); a refusal (a dialog or `blocked`) waits for the user, then sends again."""
    while True:
        rc, out, err = script(env, "send.py", "--name", worker["name"], *what)
        if rc == 0 and delivered(out):
            return True, err
        if rc != 3 or not answered_by_user(env, worker, visible(env, worker["pane"])):
            return False, err


def brief(briefs, name, ask="reply with the word ready."):
    path = os.path.join(briefs, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    while os.path.exists(path):   # a second brief within the same second
        time.sleep(1)
        path = os.path.join(briefs, f"{name}-{time.strftime('%Y%m%d-%H%M%S')}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# [{name}] Live check\n\n## Goal\nThis is a check of the tooling, not a coding task. Change no "
                f"file and {ask}\n")
    return path


def reports_unavailable(rc, out, err):
    """A refused worker has no output. For a started worker use the marker after any dialog.

    Only the registration error names the repair command. Keep other launch failures visible,
    especially a dialog left unanswered. Once the start succeeds the tab must be cleaned up even
    if its hook never ran. The caller records it before consulting this function.
    """
    if rc == 1:
        return "hooks.py on" in err
    return rc == 0 and not (out or {}).get("hooks_live")


def session_marker(env, entry):
    pane = entry["pane"]
    rc, text, _ = run(["herdr", "pane", "get", pane], env)
    if rc or not text:
        return None
    return (json.loads(text)["result"]["pane"].get("tokens") or {}).get("hpw_live")


def marker_after_dialog(env, name, timeout_s=MARKER_S):
    """hooks_live from pane metadata once the agent started behind the dialog: start.py's output had none."""
    deadline = time.time() + timeout_s
    while True:
        entry = readonly.worker_entry(readonly.read_workers(), name)
        live = entry.get("pane") and session_marker(env, entry)
        if live or time.time() >= deadline:
            return bool(live)
        time.sleep(1)


def result_text(event):
    return event.get("reply") or ""


def declaration(kind):
    command = commands.declare(os.path.join(SCRIPTS, "declare.py"), kind)
    return f'run `{command}` as your last command and then reply'
