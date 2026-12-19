#!/usr/bin/env python3
"""What one worker cost: every agent session that ran in its directory, per session and model, counted when asked.

Usage:
  cost.py --name N      worker N's directory: agents.json's home, else its newest brief's Worktree or Working directory
  cost.py --dir PATH    the directory PATH

Sessions are every one sessions.py's store rules find for the directory. Each agent with one gets one call of
`npx -y ccusage@20.1.3 [codex|antigravity] session --json --offline`: Node (npx on PATH) is the only prerequisite,
the first run downloads ccusage, and the pinned version prices the same way every time. Nothing is stored.

Prints JSON {ccusage (version), offline: true, dir, sessions, models, usd, unpriced}:
  sessions  [{name, agent, session, models, usd}], oldest first. name: the worker its first user line names (the
            brief it points to: `- Worker:` line or `# [<name>]` title; else its `[<name>]`), or null
  models    [{model, input, cache_creation, cache_read, output, usd}], per session and as totals per model; usd is
            null where ccusage gives a codex session's cost without a split by model (several models)
  usd       the total; unpriced: the models ccusage has no price for, counted as 0
A session ccusage does not list has no models and usd 0.
Tokens (input, cache_creation, cache_read, output) come from ccusage's
        claude, agy  inputTokens, cacheCreationTokens (holds claude's cacheCreation1hTokens), cacheReadTokens,
                     outputTokens; usd = cost
        codex        inputTokens (the uncached part), cacheCreationTokens, cacheReadTokens (the cached input),
                     outputTokens (holds reasoningOutputTokens); usd = the session's costUSD

Exits 0 when it counted (no sessions: an empty list, no ccusage call); 1 when npx is missing, ccusage fails (its
stderr follows), nothing names the worker, or on bad arguments.
"""
import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owners  # noqa: E402
import sessions  # noqa: E402

CCUSAGE = "20.1.3"
SUBCOMMAND = {"claude": ["session"], "codex": ["codex", "session"], "agy": ["antigravity", "session"]}
TOKENS = ("input", "cache_creation", "cache_read", "output")
FIELDS = dict(zip(TOKENS, ("inputTokens", "cacheCreationTokens", "cacheReadTokens", "outputTokens")))
WORKDIR_LINE = re.compile(r"^- Working directory: `(.+?)`")
TASK_NAME = re.compile(r"^\[([^\]\s]+)\] ")
BRIEF_PATH = re.compile(r"\b[Rr]ead (?:the brief at )?(/\S+?\.md)\b")


class Failed(Exception):
    pass


def brief_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except (OSError, ValueError):
        return []


def brief_worker(lines):
    """The worker a brief names: its `- Worker:` line, else its `# [<name>]` title, else None."""
    worker = next((m.group(1) for m in map(owners.WORKER_LINE.match, owners.environment(lines)) if m), None)
    title = next((m.group(1) for m in map(owners.TITLE.match, lines) if m), None)
    return worker or title


def workdir_dir(name):
    """The `- Working directory:` of the newest brief naming worker `name` (a --dir worker), or None."""
    folder = owners.briefs_dir()
    try:
        paths = [os.path.join(folder, n) for n in os.listdir(folder) if n.endswith(".md")]
    except OSError:
        return None
    for path in sorted(paths, key=os.path.getmtime, reverse=True):
        lines = brief_lines(path)
        found = next((m.group(1) for m in map(WORKDIR_LINE.match, owners.environment(lines)) if m), None)
        if found and brief_worker(lines) == name:
            return found
    return None


def worker_dir(name):
    return sessions.record(name)[0] or workdir_dir(name)


def name_of(line):
    """The worker a session's first user line names: the brief it points to, else its `[<name>]`, else None."""
    if not line:
        return None
    path = BRIEF_PATH.search(line)
    from_brief = brief_worker(brief_lines(path.group(1))) if path else None
    bracket = TASK_NAME.match(line)
    return from_brief or (bracket.group(1) if bracket else None)


def typed(text):
    """Text the user typed, not context the agent injects (`<environment_context>`, `<command-name>`, ...)."""
    return isinstance(text, str) and bool(text.strip()) and not text.lstrip().startswith("<")


def claude_texts(rec):
    """The text parts of a claude user record (none for a meta record or a tool result)."""
    message = rec.get("message") if rec.get("type") == "user" and not rec.get("isMeta") else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return [content]
    return [c.get("text") for c in content or [] if isinstance(c, dict) and c.get("type") == "text"]


def codex_texts(rec):
    """The input_text parts of a codex user message."""
    payload = rec.get("payload") if rec.get("type") == "response_item" else None
    if not isinstance(payload, dict) or payload.get("role") != "user":
        return []
    parts = payload.get("content") or []
    return [c.get("text") for c in parts if isinstance(c, dict) and c.get("type") == "input_text"]


def first_typed(path, texts):
    return next((t for rec in sessions.records(path) for t in texts(rec) if typed(t)), None)


def agy_firsts():
    """{conversation id: its first typed line} from agy's history.jsonl (slash commands left out)."""
    firsts = {}
    for rec in sessions.records(os.path.join(sessions.agy_home(), "history.jsonl")):
        if rec.get("type") != "slash_command" and typed(rec.get("display")):
            firsts.setdefault(rec.get("conversationId"), rec["display"])
    return firsts


def found_sessions(d):
    """[(agent, store entry, first user line)] of every session in d, oldest first."""
    out = [("claude", s, first_typed(s["path"], claude_texts)) for s in sessions.claude_sessions(d)]
    out += [("codex", s, first_typed(s["path"], codex_texts)) for s in sessions.codex_sessions(d)]
    agy = list(sessions.agy_sessions(d))
    firsts = agy_firsts() if agy else {}
    out += [("agy", s, firsts.get(s["id"])) for s in agy]
    return sorted(out, key=lambda x: x[1]["updated_at"])


def ccusage(agent):
    """ccusage's JSON listing of `agent`'s sessions."""
    cmd = ["npx", "-y", f"ccusage@{CCUSAGE}", *SUBCOMMAND[agent], "--json", "--offline"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{' '.join(cmd)} failed: {e}") from e
    if p.returncode != 0:
        raise Failed(f"{' '.join(cmd)} exited {p.returncode}:\n{p.stderr.strip()}")
    try:
        data = json.loads(p.stdout)
    except ValueError as e:
        raise Failed(f"{' '.join(cmd)} printed no JSON: {e}") from e
    return data if isinstance(data, dict) else {}


def tokens(src):
    return {k: int(src.get(field) or 0) for k, field in FIELDS.items()}


def breakdown_models(entry):
    return [{"model": m.get("modelName"), **tokens(m), "usd": m.get("cost")}
            for m in entry.get("modelBreakdowns") or [] if isinstance(m, dict)]


def codex_models(entry):
    models = entry.get("models") if isinstance(entry.get("models"), dict) else {}
    usd = entry.get("costUSD") if len(models) == 1 else None
    return [{"model": name, **tokens(m), "usd": usd} for name, m in models.items() if isinstance(m, dict)]


def store_key(agent, found):
    """The key ccusage lists a store session under: claude's period, codex's sessionFile, agy's sessionId."""
    return os.path.basename(found["path"])[:-len(".jsonl")] if agent == "codex" else found["id"]


LISTING = {   # agent: (ccusage's list key, the session key in it, its models, its session cost key)
    "claude": ("session", "period", breakdown_models, "totalCost"),
    "codex": ("sessions", "sessionFile", codex_models, "costUSD"),
    "agy": ("sessions", "sessionId", breakdown_models, "totalCost"),
}


def priced(agent, data):
    """({key: (models, usd)}, unpriced model names) from ccusage's listing of one agent."""
    rows_key, key, models, usd = LISTING[agent]
    rows = [e for e in data.get(rows_key) or [] if isinstance(e, dict) and e.get(key)]
    unpriced = (data.get("totals") or {}).get("unpricedModels") or []
    return {e[key]: (models(e), e.get(usd) or 0) for e in rows}, set(unpriced)


def listings(agents):
    """{agent: priced listing} for each agent, the ccusage calls run side by side."""
    if not agents:
        return {}
    if not shutil.which("npx"):
        raise Failed("npx not found: cost.py runs ccusage through npx, so it needs Node on PATH (nothing else to "
                     "install)")
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(agents)) as pool:
        calls = {agent: pool.submit(ccusage, agent) for agent in agents}
        return {agent: priced(agent, call.result()) for agent, call in calls.items()}


def money(x):
    return None if x is None else round(x, 6)


def model_totals(rows):
    totals = {}
    for m in rows:
        t = totals.setdefault(m["model"], {"model": m["model"], **dict.fromkeys(TOKENS, 0), "usd": 0})
        for k in TOKENS:
            t[k] += m[k]
        t["usd"] = None if t["usd"] is None or m["usd"] is None else t["usd"] + m["usd"]
    return [dict(t, usd=money(t["usd"])) for t in totals.values()]


def report(d, found, priced_by_agent):
    out, unpriced = [], set()
    for agent, s, line in found:
        table, missing = priced_by_agent[agent]
        models, usd = table.get(store_key(agent, s), ([], 0))
        unpriced |= missing & {m["model"] for m in models}
        out.append({"name": name_of(line), "agent": agent, "session": s["id"],
                    "models": [dict(m, usd=money(m["usd"])) for m in models], "usd": money(usd)})
    return {"ccusage": CCUSAGE, "offline": True, "dir": d, "sessions": out,
            "models": model_totals([m for s in out for m in s["models"]]),
            "usd": money(sum(s["usd"] for s in out)), "unpriced": sorted(unpriced)}


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--dir")
    try:
        a = p.parse_args()
    except SystemExit as e:   # argparse exits 2 on bad arguments; this script's contract is 1
        raise SystemExit(1 if e.code else 0) from e
    d = a.dir if a.dir is not None else worker_dir(a.name)
    try:
        if not d:
            raise Failed(f"nothing names worker {a.name}: no agents.json entry and no brief with its directory")
        d = os.path.abspath(d)
        found = found_sessions(d)
        result = report(d, found, listings(sorted({agent for agent, _, _ in found})))
    except Failed as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
