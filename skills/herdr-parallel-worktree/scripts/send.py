#!/usr/bin/env python3
"""Send work to a running worker.

Usage:
  send.py --name N (--text T | --file PATH) [--wait-ms 600000]

Codex worktree owners receive commit escalation guidance in file briefs.
--text sends T; --file finalizes PATH in place, selecting the closing paragraph from N's mode in agents.json
(worktree, tab-of, dir; a recorded worker is required).
It then sends "[N] Follow-up: read PATH and follow it.". A blocked worker or a dialog on its screen is refused;
a working one is waited for up to --wait-ms, then sent to either way.
Prints {"sent", "bytes", "arrives_as" ("pasted" for a newline or over 800 characters, else "plain"), "status_before",
"receiver_context_tokens" (from its session record, or null)}, plus "reason" ("blocked" or "dialog")
and "dialog" on a refusal.

Exit codes:
  0  sent.
  3  refused, with JSON describing the refusal.
  1  nothing was sent; stderr says why (including file validation or missing worker mode).
  2  invalid CLI arguments.
DATA_DIR is ${HERDR_SKILLS_DATA_HOME:-~/.local/share/herdr-skills}/herdr-parallel-worktree.
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import replies  # noqa: E402
import metadata  # noqa: E402
import herdr_cli  # noqa: E402
import steps  # noqa: E402
import tabs  # noqa: E402

PLAIN_LIMIT = 800


def refuse(out, reason, name, prompt=None):
    out.update(reason=reason, **({"dialog": prompt} if prompt else {}))
    print(json.dumps(out))
    what = f"a dialog is open ({prompt})" if prompt else "it is blocked on a dialog"
    print(f"{name}: {what}: nothing was sent", file=sys.stderr)
    return 3


def finalize_file(name, path):
    entry = tabs.get(name) or {}
    mode = entry.get("mode")
    if mode not in ("worktree", "tab-of", "dir"):
        raise steps.StepFailed(f"no worker mode for {name} in {tabs.registry_path()}")
    args = [sys.executable, os.path.join(HERE, "finalize-brief.py"), path, "--mode", mode]
    args.extend(["--agent", entry.get("agent", "claude")])
    result = subprocess.run(args, capture_output=True, text=True, check=False)
    if result.returncode:
        raise steps.StepFailed(result.stderr.strip())


def text_of(a):
    if a.text is not None:
        return a.text
    if not os.path.isfile(a.file):
        raise steps.StepFailed(f"file not found: {a.file}")
    finalize_file(a.name, a.file)
    return f"[{a.name}] Follow-up: read {os.path.abspath(a.file)} and follow it."


def send_text(a):
    text = text_of(a)
    if not text.strip():
        raise steps.StepFailed("nothing to send: the text is empty")
    out = {"sent": False, "bytes": len(text.encode("utf-8")),
           "arrives_as": "pasted" if "\n" in text or len(text) > PLAIN_LIMIT else "plain",
           "status_before": None, "receiver_context_tokens": context_tokens(a.name)}
    out["status_before"], refusal, prompt, _ = steps.deliver(a.name, text, a.wait_ms)
    if refusal:
        return refuse(out, refusal, a.name, prompt)
    out["sent"] = True
    print(json.dumps(out))
    return 0


def context_tokens(name):
    tab = tabs.get(name)
    if not tab:
        return None
    info, _ = herdr_cli.call("agent", "get", name)
    agent = (info or {}).get("agent") or {}
    if not agent.get("pane_id"):
        return None
    try:
        values = metadata.tokens(agent["pane_id"])
        return replies.lookup(tab, agent, values)["context_tokens"]
    except (RuntimeError, OSError, ValueError):
        return None


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--name", required=True)
    what = p.add_mutually_exclusive_group(required=True)
    what.add_argument("--text")
    what.add_argument("--file", metavar="PATH")
    p.add_argument("--wait-ms", type=int, default=600000)
    a = p.parse_args(argv)
    try:
        return send_text(a)
    except steps.StepFailed as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
