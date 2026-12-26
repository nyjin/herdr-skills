"""Final messages from the native session logs. Pane metadata, never reply text, determines the kind."""
import datetime
import os

import sessions


def after(records, seq):
    """Skip earlier turns. Logs without timestamps still supply their last final message."""
    for row in records:
        stamp = row.get("timestamp")
        if isinstance(stamp, str):
            try:
                stamp = datetime.datetime.fromisoformat(stamp).timestamp() * 1000
            except ValueError:
                stamp = None
        if not isinstance(stamp, (int, float)) or stamp >= seq:
            yield row


def text_content(content):
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if b.get("type") in ("text", "output_text"))
    return content


def claude(records):
    reply, tokens = None, None
    for row in records:
        if row.get("type") == "user" and reply:
            break
        if row.get("type") == "assistant":
            message = row.get("message") or {}
            usage = message.get("usage")
            if usage:
                keys = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
                tokens = sum(usage.get(key) or 0 for key in keys)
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
    reply, usage = None, {}
    for row in records:
        if "PLANNER_RESPONSE" in row.values() and row.get("content"):
            reply = row.get("content")
        if "input_tokens" in row:
            usage = row
    return reply, usage.get("input_tokens", 0) + usage.get("cache_read_tokens", 0) if usage else None


READ = {"claude": claude, "codex": codex, "agy": agy}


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
        return int(tokens.get("transcript_seq") or os.path.getmtime(path) * 1000) >= int(tokens.get("seq") or 0)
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


def lookup(tab, agent, tokens):
    kind = tab["agent"]
    session, path = conversation(tab, agent, tokens)
    seq = int(tokens.get("seq") or 0)
    end = None
    if kind == "agy" and seq and tokens.get("transcript_turn") == tokens.get("seq"):
        end = int(tokens["transcript_end"])
    reply, context = READ[kind](after(sessions.records(path, end), seq)) if path else (None, None)
    return {"session": session, "reply": reply, "context_tokens": context}
