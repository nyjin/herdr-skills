"""Read and update the worker's herdr pane. One pending declaration or stop per pane."""
import re
import time

import herdr_cli

SOURCE = "herdr-pw"
PENDING = ("kind", "seq", "declared", "file", "replaces", "stop", "stop_seq")


FACTS = ("hpw_reported", "background", "transcript", "transcript_seq", "transcript_end", "transcript_turn", "hpw_ack", "hpw_live")
SEQUENCE = re.compile(r"hpw_([0-9]{1,16})_(seq|stop_seq)")


def key(field, seq=None):
    """Only pending tokens belong to a report generation. Session facts survive consumption."""
    if field in PENDING:
        return f"hpw_{seq}_{field}"
    return field if field.startswith("hpw_") else "hpw_" + field


def sequence(values):
    return values.get("seq") or values.get("stop_seq")


def declared_ms(values):
    """Sequence ids are monotonic, but session timestamps use the actual wall clock."""
    return int(values.get("declared") or sequence(values) or 0)


def valid_report(values):
    if not all(re.fullmatch(r"[0-9]{1,16}", values.get(k, "0")) for k in ("replaces", "declared")):
        return False
    if values.get("stop_seq"):
        return bool(values.get("stop")) and not values.get("kind")
    return values.get("kind") in ("result", "question") and not values.get("stop")


def decode(raw):
    """Ignore foreign tokens and incomplete reports, even if they look like a question."""
    values = {name: raw[key(name)] for name in FACTS if isinstance(raw.get(key(name)), str)}
    for name, seq in raw.items():
        match = SEQUENCE.fullmatch(name)
        if match and seq == match[1]:
            report = {k: raw[key(k, seq)] for k in PENDING if isinstance(raw.get(key(k, seq)), str)}
            if valid_report(report):
                values.update(report)
                break
    return values


def pane(pane_id, timeout=5):
    result, error = herdr_cli.call("pane", "get", pane_id, timeout=timeout)
    if error:
        raise RuntimeError(error)
    info = result["pane"]
    return dict(info, tokens=decode(info.get("tokens") or {}))


def tokens(pane_id, timeout=5):
    return pane(pane_id, timeout)["tokens"]


def update(pane_id, values, remove=(), labels=False, show=None):
    args = ["pane", "report-metadata", pane_id, "--source", SOURCE]
    seq = sequence(values)
    for field, value in values.items():
        args.extend(["--token", f"{key(field, seq)}={value}"])
    for field in remove:
        args.extend(["--clear-token", field])
    if labels:
        args.append("--clear-state-labels")
    label = show or values.get("kind")
    if label:
        for state in ("idle", "done"):
            args.extend(["--state-label", f"{state}={label}"])
    _, error = herdr_cli.call(*args, timeout=5)
    if error:
        raise RuntimeError(error)


def clear(pane_id, keys, labels=False):
    update(pane_id, {}, [key(field) for field in keys], labels)


def report_keys(values):
    return [key(field, sequence(values)) for field in PENDING if field in values]


def consume(pane_id, values, *, remember=False):
    """Only clear this report, even if its successor arrives during the CLI call."""
    # If the local registry is full, clear and remember delivery in one pane update.
    note = {"hpw_reported": sequence(values)} if remember else {}
    update(pane_id, note, report_keys(values), labels=True)
    # A concurrent publish can lose its label when the old one is removed.
    try:
        latest = tokens(pane_id)
        if latest.get("kind"):
            update(pane_id, {}, show=latest["kind"])
    except RuntimeError:
        pass  # a failed cosmetic refresh cannot undo delivery


def now_ms():
    return str(time.time_ns() // 1_000_000)


def publish(pane_id, values, current):
    """Count earlier reports, including declarations replaced before a retry succeeded."""
    replaced = int(values.get("replaces", 0))
    if current.get("kind") or current.get("stop"):
        replaced += 1 + int(current.get("replaces", 0))
    message = dict(values, replaces=str(replaced))
    if sequence(current) == sequence(message):
        field = "seq" if "kind" in message else "stop_seq"
        message[field] = str(int(sequence(current)) + 1)
        if "hpw_ack" in message:
            message["hpw_ack"] = message[field]
    update(pane_id, message, report_keys(current), labels="stop" in message)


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
