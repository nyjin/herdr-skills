"""herdr's JSON command line, for the skill's scripts: one way to call it and one error vocabulary."""
from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess

UNAVAILABLE = "herdr_unavailable"
LIVE = ("working", "blocked")   # the agent_status of an agent whose turn runs, or waits on a dialog


def reply(args, timeout=60):
    """(herdr's JSON object or None, exit code, output). None when herdr could not be run, did not answer within
    `timeout` seconds or printed no JSON object; the output then says why."""
    try:
        p = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return None, None, str(e)
    out = p.stdout.strip() or p.stderr.strip()   # herdr writes error JSON to stderr
    try:
        data = json.loads(out) if out else {}
    except ValueError:
        return None, p.returncode, out
    return (data if isinstance(data, dict) else None), p.returncode, out


def answered(data, rc):
    """Whether reply()'s (data, rc) is a result."""
    return data is not None and rc == 0 and "result" in data


class HerdrError(RuntimeError):
    def __init__(self, args, error, output: str):
        details = error if isinstance(error, dict) else {}
        self.code: str | None = details.get("code")
        self.reported_message = details.get("message", "")
        self.message: str = self.reported_message or output[:200]
        self.call_code = (self.code or "herdr_error") if error else UNAVAILABLE
        super().__init__(f"herdr {' '.join(args[:2])}: {self.code or output[:200]}")


def _result(args, timeout, *, strict):
    data, rc, output = reply(args, timeout)
    error = data.get("error") if data else None
    # Only call() accepts silent metadata writes and prioritizes an error over a simultaneous result.
    if not strict:
        if args[:2] == ("pane", "report-metadata") and rc == 0 and not output:
            return {}
        if error:
            raise HerdrError(args, error, output)
    if data is not None and answered(data, rc):
        return data["result"]
    raise HerdrError(args, error, output)


def result(*args: str, timeout: float = 60) -> dict:
    """Return the result or raise HerdrError with the command and failure details."""
    return _result(args, timeout, strict=True)


def call(*args, timeout=60):
    """(result, None) on success, using {} for a silent pane metadata write, or (None, error code)."""
    try:
        return _result(args, timeout, strict=False), None
    except HerdrError as e:
        return None, e.call_code


def integration_status() -> str | None:
    """Return the plain integration listing when herdr succeeds."""
    try:
        result = subprocess.run(["herdr", "integration", "status"], capture_output=True, text=True,
                                timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def pane_text(pane, source="visible", lines=40, timeout=60):
    """What the pane shows (`herdr pane read` prints plain text), or "" when it cannot be read."""
    try:
        p = subprocess.run(["herdr", "pane", "read", pane, "--source", source, "--lines", str(lines)],
                           capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return p.stdout.rstrip() if p.returncode == 0 else ""


def subscribe(panes):
    """Open the event stream before taking catch-up snapshots."""
    subscriptions = [{"type": "pane." + event} for event in ("updated", "agent_detected", "exited", "closed")]
    subscriptions.extend({"type": "pane.agent_status_changed", "pane_id": pane} for pane in panes)
    request = {"id": "wait", "method": "events.subscribe", "params": {"subscriptions": subscriptions}}
    with contextlib.ExitStack() as stack:
        stream = stack.enter_context(socket.socket(socket.AF_UNIX))
        stream.settimeout(5)
        stream.connect(os.environ["HERDR_SOCKET_PATH"])
        stream.sendall((json.dumps(request) + "\n").encode())
        reader = stack.enter_context(stream.makefile("rb", buffering=0))
        if json.loads(reader.readline()).get("result", {}).get("type") != "subscription_started":
            raise OSError("herdr refused subscription")
        stack.pop_all()
        return reader
