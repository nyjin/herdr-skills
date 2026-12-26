"""Final messages from the native session logs. Pane metadata, never reply text, determines the kind."""
import datetime
import os

import metadata
import sessions


def timestamp(row):
    stamp = row.get("timestamp")
    if isinstance(stamp, str):
        try:
            return datetime.datetime.fromisoformat(stamp).timestamp() * 1000
        except ValueError:
            return None
    return stamp if isinstance(stamp, (int, float)) else None


def starts_turn(row):
    payload = row.get("payload")
    if isinstance(payload, dict) and payload.get("type") in ("task_started", "user_message"):
        return True
    return row.get("type") in ("user", "USER_INPUT")


def after(records, tokens):
    """After a clock reset, an older turn may also pass the timestamp filter.

    Locate the latest turn that had already started at declaration time. Keep the
    pre-reset answer out of the candidate set while the new answer is still being written.
    """
    seq = metadata.declared_ms(tokens)
    if "declared" in tokens:
        records = declaring_turn(records, seq)
    for row in records:
        stamp = timestamp(row)
        if stamp is None or stamp >= seq:
            yield row


def declaring_turn(records, start):
    turn = []
    for row in records:
        if starts_turn(row):
            stamp = timestamp(row)
            if stamp is not None and stamp > start and turn:
                break
            turn.clear()
        turn.append(row)
    return turn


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


def claude(records):
    reply, tokens = None, None
    for row in records:
        if row.get("type") == "user" and reply:
            break
        if row.get("type") == "assistant":
            message = row.get("message") or {}
            tokens = usage_total(message.get("usage"), CLAUDE_INPUT, tokens)
            reply = text_content(message.get("content")) or reply
    return reply, tokens


def codex(records):
    reply = None
    for row in records:
        payload = row.get("payload") or {}
        if payload.get("type") in ("task_complete", "task_completed"):
            reply = payload.get("last_agent_message") or reply
            if reply:
                break
        elif payload.get("phase") == "final_answer":
            reply = payload.get("message") or text_content(payload.get("content"))
    return reply, None


def agy(records):
    reply, tokens = None, None
    for row in records:
        if "PLANNER_RESPONSE" in row.values() and row.get("content"):
            reply = row.get("content")
        tokens = usage_total(row, AGY_INPUT, tokens)
    return reply, tokens


READ = {"claude": claude, "codex": codex}


def find_session(kind, home, session):
    if not home:
        return {}
    try:
        return next((s for s in sessions.SESSIONS[kind](home) if not session or s["id"] == session), {})
    except OSError:   # a conversation can disappear while the store is being listed
        return {}


def current_transcript(path, tokens):
    """Allow the turn-end hook time to identify the declaring turn's transcript."""
    if tokens.get("seq") and tokens.get("transcript_turn"):
        return tokens["transcript_turn"] == tokens["seq"]
    try:
        return int(tokens.get("transcript_seq") or os.path.getmtime(path) * 1000) >= metadata.declared_ms(tokens)
    except OSError:
        return False


def conversation(tab, agent, tokens):
    """Use herdr's session when available. agy's hook identifies the JSONL transcript of its conversation."""
    kind = tab["agent"]
    session = (agent.get("agent_session") or {}).get("value") or tokens.get("hpw_live")
    home = tab.get("home") or agent.get("cwd")
    if kind == "agy":
        session = session or find_session(kind, home, None).get("id")
        path = tokens.get("transcript")
        if path and not current_transcript(path, tokens):
            path = None
    else:
        found = find_session(kind, home, session)
        session = session or found.get("id")
        path = found.get("path")
    return session, path


def agy_turn(path, tokens, seq):
    """The declaring Stop may have observed just part of the terminal JSONL row."""
    if not seq or tokens.get("transcript_turn") != tokens.get("seq"):
        return agy(after(sessions.records(path), tokens))
    end = tokens.get("transcript_end")
    if not end or end in ("0", "retry"):
        # No bytes were visible at Stop. Only the first final response can belong to this turn.
        for row in after(sessions.records(path), tokens):
            if "PLANNER_RESPONSE" in row.values() and row.get("content"):
                return agy([row])
        return None, None
    try:
        return agy(after(sessions.records(path, int(end)), tokens))
    except sessions.IncompleteTurn:
        return None, None


def lookup(tab, agent, tokens):
    kind = tab["agent"]
    session, path = conversation(tab, agent, tokens)
    seq = metadata.declared_ms(tokens)
    if not path:
        reply, context = None, None
    elif kind == "agy":
        reply, context = agy_turn(path, tokens, seq)
    else:
        reply, context = READ[kind](after(sessions.records(path), tokens))
    return {"session": session, "reply": reply, "context_tokens": context}


def latest_context(tab, agent, tokens):
    """A follow-up needs the latest usage even when an earlier declaration is still pending."""
    kind = tab["agent"]
    if kind == "codex":
        return None
    _, path = conversation(tab, agent, tokens)
    if not path:
        return None
    latest = None
    for row in sessions.records(path):
        if kind == "agy":
            latest = usage_total(row, AGY_INPUT, latest)
        elif row.get("type") == "assistant":
            latest = usage_total((row.get("message") or {}).get("usage"), CLAUDE_INPUT, latest)
    return latest
