"""Read and update the worker's herdr pane. Keep a declaration and a later stop in separate generations."""
from __future__ import annotations

import re
import time

from hpw.adapters import herdr_cli
from hpw.state import locks

SOURCE = "herdr-pw"
PENDING = ("kind", "seq", "file", "replaces", "stop", "stop_seq", "reply_ref", "path")
FACTS = ("background", "transcript", "hpw_ack", "hpw_live", "mark", "declaration", "ref", "dropped")
WORKER_TOKENS = ("hpw_name", "hpw_launch", "hpw_orchestrator", "hpw_cursor")
SEQUENCE = re.compile(r"hpw_([0-9]{1,20})_(seq|stop_seq)")


def counter():
    """Ordered across processes, even when the wall clock changes."""
    return str(time.monotonic_ns() // 1000)


def key(field, seq=None):
    if field in PENDING:
        return f"hpw_{seq}_{field}"
    return field if field.startswith("hpw_") else "hpw_" + field


def sequence(values):
    return values.get("seq") or values.get("stop_seq")


def facts(raw):
    """Keep string facts and discard malformed counters."""
    values = {name: raw[key(name)] for name in FACTS if isinstance(raw.get(key(name)), str)}
    for field in ("hpw_ack", "mark", "dropped"):
        if not re.fullmatch(r"[0-9]{1,20}", values.get(field, "0")):
            values.pop(field)
    return values


def report_at(raw, name, seq):
    """Accept a complete report indexed by its own sequence, counting an attached stop once."""
    match = SEQUENCE.fullmatch(name)
    if not match or seq != match[1]:
        return None
    report = {k: raw[key(k, seq)] for k in PENDING if isinstance(raw.get(key(k, seq)), str)}
    if not re.fullmatch(r"[0-9]{1,20}", report.get("replaces", "0")):
        return None
    if report.get("stop") and not re.fullmatch(r"[0-9]{1,20}", report.get("stop_seq", "")):
        return None
    if match[2] == "stop_seq" and "kind" in report:
        return None
    if report.get("stop") or (report.get("seq") and report.get("kind") in ("result", "question")):
        return report
    return None


def decode(raw):
    """Ignore foreign tokens and incomplete reports, even if they look like a question."""
    values = facts(raw)
    reports = [report for name, seq in raw.items() if (report := report_at(raw, name, seq))]
    if reports:
        reports.sort(key=lambda r: int(sequence(r)))
        values.update(reports[0])
        if len(reports) > 1:
            values["following"] = reports[-1]
    return values


def pending(tab, values):
    """A declaration and its same-turn stop form one report. Keep its original reference on later turns."""
    cursor = tab.get("cursor", {})
    if values.get("kind") and int(values["seq"]) <= int(cursor.get("declared", 0)):
        values = {**{k: values[k] for k in FACTS if k in values}, **values.get("following", {})}
    if not values.get("kind") and int(values.get("stop_seq", 0)) <= int(cursor.get("mark", 0)):
        return {}
    report = {k: v for k, v in values.items() if k != "following"}
    if "reply_ref" in values:
        report.update(ref=values["reply_ref"], transcript=values.get("path"))
    elif sequence(values) != values.get("declaration") and values.get("stop_seq") != values.get("mark"):
        report.pop("ref", None)
    return report


def pane(pane_id, timeout=5):
    result, error = herdr_cli.call("pane", "get", pane_id, timeout=timeout)
    if error:
        raise RuntimeError(error)
    info = result["pane"]
    return dict(info, tokens=decode(info.get("tokens") or {}))


def tokens(pane_id, timeout=5):
    return pane(pane_id, timeout)["tokens"]


def open_panes(pane_ids):
    """Decode only the requested open panes from a single listing."""
    if not pane_ids:
        return {}
    result, error = herdr_cli.call("pane", "list", timeout=2)
    if error:
        return {}
    return {info["pane_id"]: dict(info, tokens=decode(info.get("tokens") or {}))
            for info in result["panes"] if info["pane_id"] in pane_ids}


def update(pane_id, values, remove=(), labels=False, show=None, generation=None, source=SOURCE):
    args = ["pane", "report-metadata", pane_id, "--source", source]
    for field, value in values.items():
        args.extend(["--token", f"{key(field, generation or sequence(values))}={value}"])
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


def mark_worker(pane: str, *, name: str, mode: str, agent: str, model: str | None,
                effort: str | None, orchestrator: str | None) -> None:
    """Put the model last so clipping a long value preserves the other fields."""
    launch = f"{mode} {agent} {effort or '-'} {model or '-'}"
    update(pane, dict(zip(WORKER_TOKENS[:3], (name, launch, orchestrator or "-"))))


def release(pane: str) -> None:
    update(pane, {}, remove=WORKER_TOKENS)


def report_keys(values):
    return [key(field, sequence(values)) for field in PENDING if field in values]


def consume(pane_id, values):
    """Only clear this generation, even if its successor arrives during the CLI call."""
    update(pane_id, {}, report_keys(values), labels=True)
    try:
        latest = tokens(pane_id)
        if latest.get("kind"):
            update(pane_id, {}, show=latest["kind"])
    except RuntimeError:
        pass  # a failed cosmetic refresh cannot undo delivery


def publish(pane_id, values, current):
    """Replace the previous pending report and count it once."""
    replaced = int(values.get("replaces", 0))
    if sequence(current):
        replaced += 1 + int(current.get("replaces", 0))
    update(pane_id, dict(values, replaces=str(replaced)), report_keys(current), labels="stop" in values)


def matches(pane_id: str | None, session: str | None, *, guard: bool = False) -> bool:
    """A nested agent can inherit the worker environment. Check the marker when available."""
    if not pane_id:
        return False
    try:
        marker = tokens(pane_id).get("hpw_live")
    except RuntimeError:
        return guard  # keep the worker's write limits when herdr is unavailable
    return not marker or marker == session


CURSOR_FIELDS = {"m": "mark", "d": "declared", "s": "seq", "t": "settled", "n": "seen", "g": "gone"}
CURSOR_SOURCE = "herdr-pw-cursor"


def encode_cursor(cursor: dict) -> str:
    return ";".join(prefix + str(int(cursor[field])) for prefix, field in CURSOR_FIELDS.items() if field in cursor)


def decode_cursor(text: str) -> dict:
    cursor = {}
    if not isinstance(text, str):
        return cursor
    for part in text.split(";"):
        field = CURSOR_FIELDS.get(part[:1])
        if field in ("seen", "gone"):
            if part[1:] == "1":
                cursor[field] = True
        elif field and re.fullmatch("[0-9]{1,20}", part[1:]):
            cursor[field] = int(part[1:])
    return cursor


def worker(record: dict) -> dict | None:
    raw = record.get("tokens")
    if not isinstance(raw, dict):
        return None
    name = raw.get("hpw_name")
    launch = raw.get("hpw_launch")
    if not isinstance(name, str) or not name or not isinstance(launch, str):
        return None
    if len(launch.split(maxsplit=3)) != 4:
        return None
    mode, agent, effort, model = launch.split(maxsplit=3)
    caller = raw.get("hpw_orchestrator")
    return {"name": name, "mode": mode, "agent": agent, "model": None if model == "-" else model,
            "effort": None if effort == "-" else effort, "pane": record["pane_id"], "tab": record.get("tab_id"),
            "workspace": record.get("workspace_id"), "home": record.get("cwd"),
            "orchestrator_pane": None if caller == "-" else caller,
            "cursor": decode_cursor(raw.get("hpw_cursor", "")), "tokens": decode(raw),
            "agent_status": record.get("agent_status"), "focused": bool(record.get("focused")),
            "running": bool(record.get("agent") or record.get("agent_status"))}


def workers(timeout: float = 5) -> list[dict]:
    result, error = herdr_cli.call("pane", "list", timeout=timeout)
    if error:
        raise RuntimeError(error)
    return [tab for info in result["panes"] if (tab := worker(info))]


def live(timeout: float = 5) -> dict[str, dict]:
    """Prefer the running worker over a shell left behind by a failed launch."""
    found = {}
    for tab in workers(timeout):
        if tab["running"] or tab["name"] not in found:
            found[tab["name"]] = tab
    return found


def running(name: str) -> dict | None:
    result, error = herdr_cli.call("agent", "get", name)
    if error == "agent_not_found":
        return None
    if error:
        raise RuntimeError(error)
    tab = worker(result["agent"])
    return tab if tab and tab["name"] == name else None


def save_cursor(tab: dict, cursor: dict) -> bool:
    pane = tab["pane"]
    with locks.cursor(pane):
        raw = herdr_cli.result("pane", "get", pane)["pane"].get("tokens") or {}
        if raw.get("hpw_cursor", "") != encode_cursor(tab["cursor"]) or raw.get("hpw_name") != tab["name"]:
            return False
        update(pane, {"hpw_cursor": encode_cursor(cursor)}, source=CURSOR_SOURCE)
        return True


def restore(entry):
    """Put back the launch and delivery position of an open tab after a refused replacement."""
    mark_worker(entry["pane"], name=entry["name"], mode=entry["mode"], agent=entry["agent"],
                model=entry["model"], effort=entry["effort"], orchestrator=entry["orchestrator_pane"])
    if entry["cursor"]:
        update(entry["pane"], {"hpw_cursor": encode_cursor(entry["cursor"])}, source=CURSOR_SOURCE)
