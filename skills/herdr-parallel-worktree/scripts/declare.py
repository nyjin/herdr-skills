#!/usr/bin/env python3
"""Usage: declare.py --kind result|question [--file PATH]

Declare the worker's result or question on its herdr pane as the last command, then end
the turn with the reply. Use one kind per turn. herdr-pw tokens: kind, seq (epoch ms),
file (optional), replaces (number of earlier pending reports replaced).
Exit 0 when delivered or queued for the turn-end hook, 1 on storage failure, 2 on invalid usage
or outside a worker. Print delivered or queued on success. A queued declaration is under $TMPDIR/herdr-pw, keyed by pane.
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


def publish_once(pane_id, message, fresh):
    """A new declaration must be distinguishable even in the same millisecond as the last one."""
    current = metadata.tokens(pane_id)
    accepted = current.get("hpw_ack") or current.get("seq")
    if fresh and accepted and accepted.isdigit() and int(message["seq"]) <= int(accepted):
        message["declared"] = message["seq"]
        message["seq"] = str(int(accepted) + 1)
    if message["seq"] != accepted:
        message["hpw_ack"] = message["seq"]
        metadata.publish(pane_id, message, current)


def deliver(pane_id, message=None):
    """Publish a new declaration, or retry the pane's queued one from its Stop hook."""
    path = retry_path(pane_id)
    fresh = message is not None
    pending = json.loads(path.read_text()) if path.exists() else None
    if pending and message:
        message["replaces"] = str(1 + int(pending.get("replaces", 0)))
    message = message or pending
    if not message:
        return
    try:
        publish_once(pane_id, message, fresh)
    except RuntimeError:
        queue(path, message)
        return "queued"
    if pending:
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
    message = {"kind": args.kind, "seq": metadata.now_ms(), "replaces": "0"}
    if args.file:
        message["file"] = args.file
    try:
        print(deliver(pane_id, message))
    except (OSError, ValueError) as exc:
        sys.exit(f"declaration failed: {exc}")


if __name__ == "__main__":
    main()
