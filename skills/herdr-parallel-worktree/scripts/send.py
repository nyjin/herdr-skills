#!/usr/bin/env python3
"""Send work or a predefined command to a running worker.

Usage:
  send.py --name N (--text T | --file PATH | --command C [--param K=V]...) [--wait-ms 600000] [--checkout DIR]

- --text sends T as given. --file sends one line: "[N] Follow-up: read PATH and follow it." (PATH must exist, as
  an absolute path). --command loads
  C.md from DIR/.claude/herdr-commands/ (DIR: --checkout, else the worktree or directory recorded for N in
  agents.json), then DATA_DIR/commands/, then the skill's assets/commands/; replaces each {{key}} with --param
  key=value, fails while any {{...}} is left, and sends the result inline.
- The worker's state decides first (`herdr agent get N`): `blocked` is refused before anything is sent (exit 3),
  as herdr itself refuses a prompt to a blocked agent with agent_blocked. `working` waits for the turn to end
  (`herdr agent wait N --until idle --until done --until blocked --timeout <wait-ms>`) and sends either way: a line sent to a
  working tab joins its running turn. Right before sending, the visible screen is read: a dialog on it
  (scripts/dialogs.py; herdr may report one as `idle`) is refused too, since typed text would answer it.
- Prints {"sent", "bytes" (UTF-8), "arrives_as", "status_before", "receiver_context_tokens"}. "arrives_as" is
  "pasted" when the text has a newline or is over 800 characters: herdr then delivers it wrapped as pasted
  content, else as a plain user message (measured: 800 characters plain, 1,600 pasted).
  "receiver_context_tokens" is the context_tokens of the worker's newest turn-end event (DATA_DIR/events/, seen
  ones included), or
  null when there is none.

  A refusal adds "reason": "blocked" or "dialog" (then "dialog" holds the dialog's question line).

Exit codes: 0 sent; 3 refused because the worker is blocked or a dialog is open; 1 any other failure (reason on
stderr).
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dialogs  # noqa: E402
import tabs  # noqa: E402

PLAIN_LIMIT = 800
COMMAND = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")


class Failed(Exception):
    pass


def herdr(*args):
    """(result, error_code)."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True)
    except OSError:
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


def screen(pane):
    try:
        p = subprocess.run(["herdr", "pane", "read", pane, "--source", "visible", "--lines", "40"],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout if p.returncode == 0 else ""


def refuse(out, reason, name, prompt=None):
    out.update(reason=reason, **({"dialog": prompt} if prompt else {}))
    print(json.dumps(out))
    what = f"a dialog is open ({prompt})" if prompt else "it is blocked on a dialog"
    print(f"{name}: {what}: nothing was sent", file=sys.stderr)
    return 3


def command_text(a):
    if not COMMAND.match(a.command) or ".." in a.command:
        raise Failed(f"command not found: {a.command!r} is not a command name")
    checkout = a.checkout or (tabs.get(a.name) or {}).get("home")
    dirs = ([os.path.join(checkout, ".claude", "herdr-commands")] if checkout else []) + [
        os.path.join(tabs.data_dir(), "commands"), os.path.join(os.path.dirname(HERE), "assets", "commands")]
    path = next((p for p in (os.path.join(d, a.command + ".md") for d in dirs) if os.path.isfile(p)), None)
    if not path:
        raise Failed(f"command not found: {a.command}.md is in none of {', '.join(dirs)}")
    with open(path, encoding="utf-8") as f:
        text = f.read().strip()
    for param in a.param or []:
        key, sep, value = param.partition("=")
        if not sep or not key:
            raise Failed(f"--param must be KEY=VALUE: {param}")
        text = text.replace("{{" + key + "}}", value)
    left = sorted(set(PLACEHOLDER.findall(text)))
    if left:
        raise Failed(f"{path}: no --param for {', '.join(left)}")
    return text


def context_tokens(name):
    newest = None
    events = os.path.join(tabs.data_dir(), "events")
    for path in (glob.glob(os.path.join(events, f"{glob.escape(name)}-*.json"))
                 + glob.glob(os.path.join(events, "seen", f"{glob.escape(name)}-*.json"))):
        try:
            with open(path, encoding="utf-8") as f:
                event = json.load(f)
            mtime = os.path.getmtime(path)
        except (OSError, ValueError):
            continue
        if isinstance(event, dict) and event.get("name") == name and (newest is None or mtime >= newest[0]):
            newest = (mtime, event.get("context_tokens"))
    return newest[1] if newest else None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--text")
    what.add_argument("--file", metavar="PATH")
    what.add_argument("--command")
    p.add_argument("--param", action="append", metavar="KEY=VALUE")
    p.add_argument("--wait-ms", type=int, default=600000)
    p.add_argument("--checkout", metavar="DIR", help="the checkout whose .claude/herdr-commands/ comes first")
    a = p.parse_args(argv)
    if a.param and not a.command:
        p.error("--param goes with --command")
    try:
        if a.text is not None:
            text = a.text
        elif a.file:
            if not os.path.isfile(a.file):
                raise Failed(f"file not found: {a.file}")
            text = f"[{a.name}] Follow-up: read {os.path.abspath(a.file)} and follow it."
        else:
            text = command_text(a)
        if not text.strip():
            raise Failed("nothing to send: the text is empty")
        info, err = herdr("agent", "get", a.name)
        if err:
            raise Failed(f"herdr agent get {a.name} failed: {err}")
        status = (info.get("agent") or {}).get("agent_status")
        pane = (info.get("agent") or {}).get("pane_id")
        out = {"sent": False, "bytes": len(text.encode("utf-8")),
               "arrives_as": "pasted" if "\n" in text or len(text) > PLAIN_LIMIT else "plain",
               "status_before": status, "receiver_context_tokens": context_tokens(a.name)}
        if status == "blocked":
            return refuse(out, "blocked", a.name)
        if status == "working":
            herdr("agent", "wait", a.name, "--until", "idle", "--until", "done", "--until", "blocked",
                  "--timeout", str(a.wait_ms))   # a dialog during the wait ends it: herdr then refuses the prompt
        prompt = dialogs.open_dialog(screen(pane)) if pane else None
        if prompt:
            return refuse(out, "dialog", a.name, prompt)
        _, err = herdr("agent", "prompt", a.name, text)
        if err == "agent_blocked":
            return refuse(out, "blocked", a.name)
        if err:
            raise Failed(f"herdr agent prompt {a.name} failed: {err}")
    except Failed as e:
        print(str(e), file=sys.stderr)
        return 1
    out["sent"] = True
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
