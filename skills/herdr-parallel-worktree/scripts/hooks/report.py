#!/usr/bin/env python3
"""Turn-end reports of herdr workers: each agent's hook turns the end of a worker's turn into an event file.

Usage (from a hook; one hook input on stdin):
  report.py --agent claude|codex|agy session-start   the start marker: the first session to start while start.py
                                                      waits for it is the worker's own (tabs.take_marker)
  report.py --agent claude|codex|agy stop            a turn ended: write its reply and an event
  report.py --agent claude stop-failure              claude's StopFailure (an API error ended the turn): `stopped`
  report.py --agent claude ask                       PreToolUse on AskUserQuestion: deny it; questions go to the
                                                      orchestrator under a `## Question` heading

It acts only for a worker's own agent: HERDR_PW_WORKER names a tab in DATA_DIR/agents.json (tabs.py) whose `agent`
is --agent and, once the start marker recorded the worker's session, whose `session` is the input's (`session_id`,
or agy's `conversationId`). A codex or agy run started inside a worker inherits HERDR_PW_WORKER but is another
agent, or another session: it reports nothing (design doc, sections 5.8 and 6).

The reply is claude's and codex's `last_assistant_message`, or the `content` of the last PLANNER_RESPONSE line of
agy's `transcriptPath`. A claude turn that ends without a heading while one of its own background tasks runs
reports nothing: the worker wakes itself when the task ends, and a later turn end reports. A turn that ends with
`## Result` or `## Question` reports, whatever still runs (a server it left running never wakes it). The quiet
turn sets `background` on the tab, so wait.py
does not take the quiet pane for a stop meanwhile. A reply with a line `## Result` is `done`, a line `## Question`
is `question` (the later of the two wins), anything else `stopped`.

Each event writes DATA_DIR/results/<name>-<UTC time>.md (the reply) and DATA_DIR/events/<name>-<same>.json:
{name, agent, kind, time, result, excerpt (the first 300 characters of the section, or of the reply when
stopped), session, context_tokens, reason}. context_tokens: claude's last assistant usage in transcript_path
(input + cache read + cache creation), agy's last transcript line (input_tokens + cache_read_tokens), codex None.

Always exits 0, and prints only what the agent needs: `{}` for codex's Stop (codex requires JSON there), the deny
for `ask`, nothing otherwise. Errors give no output: a broken hook must never stop a worker.
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

AGENTS = ("claude", "codex", "agy")
ARGS = ("session-start", "stop", "stop-failure", "ask")
EXCERPT = 300
ASK_DENY = ("Write your question under a `## Question` heading and end your turn; the orchestrator answers it.")


def classify(reply):
    """(kind, excerpt) for a turn's reply: the later `## Result` or `## Question` line decides."""
    lines = (reply or "").splitlines()
    at, kind = None, "stopped"
    for i, line in enumerate(lines):
        heading = line.strip()
        if heading in ("## Result", "## Question"):
            at, kind = i, "done" if heading == "## Result" else "question"
    text = "\n".join(lines[at:]) if at is not None else (reply or "")
    return kind, text.strip()[:EXCERPT]


def session_of(event):
    return event.get("session_id") or event.get("conversationId")


def read_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError, TypeError):
        return []


def agy_reply(event):
    lines = [l for l in read_lines(event.get("transcriptPath")) if isinstance(l, dict)]
    reply = next((l.get("content") for l in reversed(lines) if "PLANNER_RESPONSE" in l.values()), None)
    tokens = None
    if lines:
        last = lines[-1]
        if isinstance(last.get("input_tokens"), int):
            tokens = last["input_tokens"] + (last.get("cache_read_tokens") or 0)
    return reply if isinstance(reply, str) else "", tokens


def claude_tokens(event):
    for entry in reversed(read_lines(event.get("transcript_path"))):
        usage = ((entry.get("message") or {}).get("usage") if isinstance(entry, dict)
                 and entry.get("type") == "assistant" else None)
        if isinstance(usage, dict):
            return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens",
                                                   "cache_creation_input_tokens"))
    return None


def write_event(name, agent, kind, reply, excerpt, session, tokens, reason):
    import tabs
    data = tabs.data_dir()
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now)) + f"-{int(now % 1 * 1e6):06d}"
    results, events = os.path.join(data, "results"), os.path.join(data, "events")
    os.makedirs(results, exist_ok=True)
    os.makedirs(events, exist_ok=True)
    result = os.path.join(results, f"{name}-{stamp}.md")
    with open(result, "w", encoding="utf-8") as f:
        f.write(reply)
    event = {"name": name, "agent": agent, "kind": kind,
             "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "result": result, "excerpt": excerpt,
             "session": session, "context_tokens": tokens, "reason": reason}
    path = os.path.join(events, f"{name}-{stamp}.json")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(event, f, ensure_ascii=False)
    os.replace(tmp, path)   # wait.py never reads half an event


def handle(agent, arg, event):
    import tabs
    name = os.environ.get("HERDR_PW_WORKER")
    if not name or not isinstance(event, dict):
        return None
    tab = tabs.get(name)
    if not tab or tab.get("agent") != agent:
        return None
    session = session_of(event)
    if arg == "session-start":
        tabs.take_marker(name, session, int(time.time() * 1000))
        return None
    if tab.get("session") and session != tab["session"]:
        return None
    if arg == "ask":
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                       "permissionDecisionReason": ASK_DENY}}
    tokens, reason = None, None
    if arg == "stop-failure":
        reply = event.get("last_assistant_message") or ""
        reason = event.get("error") or event.get("error_type") or "stop failure"
        kind, excerpt = "stopped", reply.strip()[:EXCERPT]
    else:
        if agent == "agy":
            reply, tokens = agy_reply(event)
            parts = [p for p in (event.get("terminationReason"), event.get("error")) if p]
            reason = ": ".join(parts) or None
        else:
            reply = event.get("last_assistant_message") or ""
            if agent == "claude":
                tokens = claude_tokens(event)
        kind, excerpt = classify(reply)
        if (agent == "claude" and kind == "stopped" and any(
                isinstance(t, dict) and t.get("status") == "running" for t in event.get("background_tasks") or [])):
            tabs.update(name, background=True)   # it wakes itself when the task ends
            return None
    if tab.get("background"):
        tabs.update(name, background=False)
    write_event(name, agent, kind, reply, excerpt, session, tokens, reason)
    return None


def main(argv):
    if len(argv) != 3 or argv[0] != "--agent" or argv[1] not in AGENTS or argv[2] not in ARGS:
        return 0
    agent, arg = argv[1], argv[2]
    out = {} if (agent, arg) == ("codex", "stop") else None
    try:
        event = json.loads(sys.stdin.read() or "null")
        out = handle(agent, arg, event) or out
    except Exception:   # a broken hook must never stop a worker
        pass
    if out is not None:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
