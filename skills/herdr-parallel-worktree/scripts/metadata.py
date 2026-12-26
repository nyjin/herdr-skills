"""Read and update the worker's herdr pane. One pending declaration or stop per pane."""
import time

import herdr_cli

SOURCE = "herdr-pw"
PENDING = ("kind", "seq", "file", "replaces", "stop", "stop_seq")


def pane(pane_id, timeout=5):
    result, error = herdr_cli.call("pane", "get", pane_id, timeout=timeout)
    if error:
        raise RuntimeError(error)
    return result["pane"]


def tokens(pane_id, timeout=5):
    return pane(pane_id, timeout).get("tokens") or {}


def update(pane_id, values, remove=(), labels=False):
    args = ["pane", "report-metadata", pane_id, "--source", SOURCE]
    for key, value in values.items():
        args.extend(["--token", f"{key}={value}"])
    for key in remove:
        args.extend(["--clear-token", key])
    if labels:
        args.append("--clear-state-labels")
    if "kind" in values:
        for state in ("idle", "done"):
            args.extend(["--state-label", f"{state}={values['kind']}"])
    _, error = herdr_cli.call(*args, timeout=5)
    if error:
        raise RuntimeError(error)


def clear(pane_id, keys, labels=False):
    update(pane_id, {}, keys, labels)


def now_ms():
    return str(time.time_ns() // 1_000_000)


def publish(pane_id, values, current):
    """Count earlier reports, including declarations replaced before a retry succeeded."""
    replaced = int(values.get("replaces", 0))
    if current.get("kind") or current.get("stop"):
        replaced += 1 + int(current.get("replaces", 0))
    message = dict(values, replaces=str(replaced))
    update(pane_id, message, [key for key in PENDING if key not in message], labels="stop" in message)


def matches(tab, pane_id, session, *, guard=False):
    """A nested agent can inherit the worker environment. Check the marker when available."""
    if tab.get("pane") and pane_id != tab["pane"]:
        return False
    marker = tab.get("session")  # legacy workers
    if pane_id and not marker:
        try:
            marker = tokens(pane_id).get("hpw_live")
        except RuntimeError:
            # Keep the recorded pane's write limits. Never grant a home or publish facts on a failed lookup.
            return guard and tab.get("pane") == pane_id
    return not marker or marker == session
