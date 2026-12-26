#!/usr/bin/env python3
"""Usage: declare.py --kind result|question [--file PATH]

Declare the worker's result or question on its herdr pane as the last command, then end
the turn with the reply. Use one kind per turn. herdr-pw tokens: kind, seq (monotonic id),
file (optional), replaces (number of earlier pending reports replaced). The turn-end hook sends
queued declarations, facts and marks in order from the same pane.
Exit 0 when delivered or queued for the turn-end hook, 1 on storage failure, 2 on invalid usage
or outside a worker. Print delivered or queued, then hpw:SEQ on its own line. The hook checks this
receipt in the current turn's tool output before attaching the reply. A queued declaration is
under $TMPDIR/herdr-pw, keyed by pane.
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

import metadata


def retry_path(pane_id):
    root = Path(os.environ.get("TMPDIR") or "/tmp")
    return root / "herdr-pw" / (pane_id.replace(":", "_") + ".json")


def queue(path, message):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
        json.dump(message, stream)
    os.replace(stream.name, path)


def publish_once(pane, message, current):
    """Acknowledgements survive consumption. A retry never reopens a returned declaration."""
    seq = message["seq"]
    accepted = max(int(current.get("hpw_ack", 0)), int(current.get("seq", 0)))
    if int(seq) > accepted:
        metadata.publish(pane, dict(message, hpw_ack=seq), current)
    elif int(current.get("dropped", 0)) < int(seq) < accepted and current.get("kind"):
        count = 1 + int(current.get("replaces", 0)) + int(message.get("replaces", 0))
        metadata.update(pane, {"replaces": str(count), "dropped": seq}, generation=current["seq"])


def end_turn(pane, turn, current):
    """Publish the facts first. Only the final update commits the reference to this turn."""
    mark = turn["mark"]
    if int(mark) <= int(current.get("mark", 0)):
        return
    seq = current.get("seq", "0")
    named = seq if int(current.get("mark", 0)) < int(seq) < int(mark) else ""
    if turn.get("stop"):
        stop = {"stop": turn["stop"], "stop_seq": mark}
        if named:
            metadata.update(pane, stop, generation=named)
        elif current.get("stop_seq") != mark and int(seq) < int(mark):
            metadata.publish(pane, stop, current.get("following", {}) if current.get("kind") else current)
    facts = {k: turn[k] for k in ("background", "transcript") if k in turn}
    metadata.update(pane, facts, [] if "background" in facts else [metadata.key("background")])
    fields = {"mark": mark, "declaration": named, "ref": turn["ref"]}
    if named or turn.get("stop"):
        fields["reply_ref"] = turn["ref"] if not named or named == turn.get("receipt") else ""
        if "transcript" in turn:
            fields["path"] = turn["transcript"]
    metadata.update(pane, fields, generation=named or mark)


def deliver(pane_id, message):
    """Replay in order. A lost reply can leave an already accepted item at the head."""
    try:
        current = metadata.tokens(pane_id)
        if "session" in message and current.get("hpw_live", message["session"]) != message["session"]:
            return "skipped"
    except RuntimeError:
        current = None
    path = retry_path(pane_id)
    backlog = json.loads(path.read_text()) if path.exists() else []
    backlog.append(message)
    if current is None:
        queue(path, backlog)
        return "queued"
    try:
        while backlog:
            if current is None:
                current = metadata.tokens(pane_id)
            item = backlog[0]
            if "kind" in item:
                publish_once(pane_id, item, current)
            elif current.get("hpw_live", item["session"]) == item["session"]:
                end_turn(pane_id, item, current)
            else:
                raise RuntimeError("session changed during retry")
            backlog.pop(0)
            current = None
    except RuntimeError:
        queue(path, backlog)
        return "queued"
    path.unlink(missing_ok=True)
    return "delivered"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["result", "question"], required=True)
    parser.add_argument("--file", help="task output path where the brief permits writing")
    args = parser.parse_args()
    pane_id = os.environ.get("HERDR_PANE_ID")
    if not os.environ.get("HERDR_PW_WORKER") or not pane_id or "/" in pane_id:
        parser.error("run inside a worker with HERDR_PW_WORKER and HERDR_PANE_ID")
    message = {"kind": args.kind, "seq": metadata.counter(), "replaces": "0"}
    if args.file:
        message["file"] = args.file
    try:
        print(deliver(pane_id, message))
        print("hpw:" + message["seq"])
    except (OSError, ValueError) as exc:
        sys.exit(f"declaration failed: {exc}")


if __name__ == "__main__":
    main()
