"""Resolve a turn mark in the agent's own record. Only unmarked reports use the latest answer."""
import re
import time

import sessions


def text_content(content):
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if b.get("type") in ("text", "output_text"))
    return content


def usage_total(usage, keys, previous):
    """Keep the previous measurement when a trailing record has no complete input count."""
    if not isinstance(usage, dict) or "input_tokens" not in usage:
        return previous
    counts = [usage.get(key, 0) for key in keys]
    if any(type(n) is not int or n < 0 for n in counts):
        return previous
    return sum(counts)


CLAUDE_INPUT = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
AGY_INPUT = ("input_tokens", "cache_read_tokens")


def reference(agent, event, previous=None):
    """Allow a transcript writer to finish flushing before publishing the turn mark."""
    if agent == "codex":
        return event.get("turn_id") or ""
    path = event.get("transcriptPath") or event.get("transcript_path")
    expected = event.get("last_assistant_message")
    after = 0
    if agent == "agy" and previous and previous.get("transcript") == path:
        position = previous.get("ref") or ""
        if not position.isdigit():
            return ""
        after = int(position)
    if path:
        for attempt in range(5):
            if attempt:
                time.sleep(0.05)
            ref, reply, _ = final(agent, path, prompt=event.get("lastUserInput"), after=after)
            if ref and reply and (not expected or expected == reply):
                return ref
    return ""


def receipt(agent, event, ref):
    """Only a declare.py receipt from this turn can bind its reply to a pending generation."""
    path = event.get("transcriptPath") or event.get("transcript_path")
    if not ref or not path:
        return ""
    active, seq = False, ""
    for number, row in sessions.rows(path):
        if agent == "codex":
            payload = row.get("payload") or {}
            if row.get("type") == "turn_context" or payload.get("type") == "task_started":
                active = payload.get("turn_id") == ref
            output = payload.get("output") if payload.get("type") == "function_call_output" else None
        elif agent == "claude":
            if row.get("uuid") == ref:
                return seq
            if row.get("type") != "user":
                continue
            blocks = (row.get("message") or {}).get("content")
            blocks = blocks if isinstance(blocks, list) else []
            results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
            if not results:
                active, seq = True, ""
                continue
            output = "\n".join(text_content(b.get("content")) or "" for b in results)
        else:
            if number == ref:
                return seq
            if "USER_INPUT" in row.values():
                active, seq = True, ""
                continue
            output = row.get("content") if "PLANNER_RESPONSE" not in row.values() else None
        if active and (match := re.search(r"hpw:([0-9]+)\b", str(output))):
            seq = match[1]
    return seq if agent == "codex" else ""


def codex(path, ref):
    turn = reply = None
    for row in sessions.records(path):
        payload = row.get("payload") or {}
        if payload.get("type") == "task_started" or row.get("type") == "turn_context":
            turn = payload.get("turn_id")
        if ref is not None and (not ref or (payload.get("turn_id") or turn) != ref):
            continue
        if payload.get("type") in ("task_complete", "task_completed"):
            reply = payload.get("last_agent_message") or reply
        elif payload.get("phase") == "final_answer":
            reply = payload.get("message") or text_content(payload.get("content"))
    return reply


def agy(path, ref, prompt, after):
    """Only mark a complete planner row. A new input or a partial line invalidates its predecessor."""
    found, reply, context = "", None, None
    same_turn = not after and not prompt
    for number, row in sessions.rows(path):
        context = usage_total(row, AGY_INPUT, context)
        if "USER_INPUT" in row.values():
            same_turn = int(number) > after and (not prompt or row.get("content") == prompt)
        found = ""
        if "PLANNER_RESPONSE" in row.values() and same_turn and row.get("content"):
            found, reply = number, row["content"]
            if number == ref:
                return found, reply, context
    return (found, reply, context) if ref is None else ("", None, None)


def final(kind, path, ref=None, prompt=None, after=0):
    if kind == "agy":
        return agy(path, ref, prompt, after)
    found, reply, context = "", None, None
    for row in sessions.records(path):
        if row.get("type") == "user":
            found = ""
        elif row.get("type") == "assistant":
            message = row.get("message") or {}
            context = usage_total(message.get("usage"), CLAUDE_INPUT, context)
            text = text_content(message.get("content"))
            found = (row.get("uuid") or message.get("id")) if text else ""
            reply = text or reply
        if ref and found == ref:
            return found, reply, context
    if ref is not None:
        return "", None, None
    return found, reply, context


def find_session(kind, home, session):
    if not home:
        return {}
    try:
        return next((s for s in sessions.SESSIONS[kind](home) if not session or s["id"] == session), {})
    except OSError:   # a conversation can disappear while the store is being listed
        return {}


def conversation(tab, agent, tokens):
    """Use herdr's session when available. agy's hook identifies the JSONL transcript of its conversation."""
    kind = tab["agent"]
    session = (agent.get("agent_session") or {}).get("value") or tokens.get("hpw_live")
    home = tab.get("home") or agent.get("cwd")
    if kind == "agy":
        session = session or find_session(kind, home, None).get("id")
        path = tokens.get("transcript")
    else:
        found = find_session(kind, home, session)
        session = session or found.get("id")
        path = found.get("path")
    return session, path


def lookup(tab, agent, tokens):
    kind = tab["agent"]
    session, path = conversation(tab, agent, tokens)
    ref = tokens.get("ref")
    reply = context = None
    if path and kind == "codex":
        reply = codex(path, ref)
    elif path:
        _, reply, context = final(kind, path, ref)
    return {"session": session, "reply": reply, "context_tokens": context}


def latest_context(tab, agent, tokens):
    """A follow-up needs the latest usage even while an earlier declaration is pending."""
    if tab["agent"] == "codex":
        return None
    _, path = conversation(tab, agent, tokens)
    return final(tab["agent"], path)[2] if path else None
