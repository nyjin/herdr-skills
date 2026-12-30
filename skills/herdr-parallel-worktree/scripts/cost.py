#!/usr/bin/env python3
"""What the workers in one directory cost: every agent session that ran there, per session and model, when asked.

Usage:
  cost.py --name N      worker N's directory: agents.json's home, else its brief's Worktree, else Working directory
  cost.py --dir PATH    the directory PATH
  --table               with either choice, print aligned tables instead of JSON
Every worker of the directory counts (tabs beside it share it): add up the sessions by name for one of them.
Sessions are every one sessions.py's store rules find there while the stores keep them (claude prunes logs after 30
days by default; compressed codex rollouts, .jsonl.zst, are not read). Each run uses `npx --before` to resolve the
newest ccusage published at least 7 days before the run (Node, npx on PATH, downloads ccusage as needed). That
version's built-in table prices sessions with --offline; only missing model prices are taken without --offline.

Prints JSON {ccusage (version), pricing, dir, sessions, models, usd, unpriced}:
  pricing   {table: "ccusage <version> built-in", online: [models with prices taken online], online_at: time or null}
  sessions  [{name, agent, session, models, usd}], oldest first. name: the worker the session's first user line
            that names a brief points to (that brief's `- Worker:` line or `# [<name>]` title, else the line's
            `[<name>]`), or null; several sessions may share it (--replace, reopen)
  models    [{model, input, cache_creation, cache_read, output, usd}], per session and as totals per model
  usd       the total; unpriced: models with missing prices (their breakdowns use ccusage's cost, usually 0)
Tokens (input, cache_creation, cache_read, output) are ccusage's inputTokens, cacheCreationTokens, cacheReadTokens,
outputTokens; usd its cost. Claude's cache_creation holds 1-hour tokens; codex input is uncached, cache_read cached,
output holds reasoning tokens. An unlisted session costs 0 only when its agent has a row of the expected period form.

--table shows the directory, total USD, ccusage version and price table, online models and time when used, and
unpriced models when present. Sessions are grouped by name (name, agent, session, USD), with a subtotal per name;
unnamed sessions show "-" without a subtotal. Each model has input, cache_creation, cache_read and output tokens
with thousands separators, and USD. All USD amounts in the tables are rounded to four decimal places.

Exits 0 on a report (no sessions: empty list; failed online call: warning and built-in prices); 1 for missing npx,
failed version resolution or ccusage (its stderr follows), a changed listing shape, a found agent with no row of the
expected period form, an ambiguous session key or Claude filename, an unknown worker or bad arguments. Stores nothing.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "hooks"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owners  # noqa: E402
import sessions  # noqa: E402

MIN_AGE_DAYS = 7
VERSION_LINE = re.compile(r"^ccusage ([0-9]+\.[0-9]+\.[0-9]+)$", re.MULTILINE)
AGENTS = {"claude": "claude", "codex": "codex", "antigravity": "agy"}   # ccusage's agent label: ours
TOKENS = ("input", "cache_creation", "cache_read", "output")
FIELDS = dict(zip(TOKENS, ("inputTokens", "cacheCreationTokens", "cacheReadTokens", "outputTokens")))
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
STORE_KEYS = {"claude": UUID, "antigravity": UUID, "codex": rf"rollout-\d{{4}}-\d\d-\d\dT\d\d-\d\d-\d\d-{UUID}"}
BREAKDOWN_TYPES = {"modelName": (str,), **dict.fromkeys(FIELDS.values(), (int,)), "cost": (int, float)}
WORKDIR_LINE = re.compile(r"^- Working directory: `(.+?)`")
TASK_NAME = re.compile(r"^\[([^\]\s]+)\] ")
BRIEF_PATH = re.compile(r"\b[Rr]ead (?:the brief at )?(/\S+?\.md)\b")
AGY_USER_INPUT = 14   # the step_type of a user's input in an agy conversation


class Failed(Exception):
    pass


def brief_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().splitlines()
    except (OSError, ValueError):
        return []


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
        if found and owners.brief_worker(lines) == name:
            return found
    return None


def worker_dir(name):
    return sessions.record(name)[0] or workdir_dir(name)


def name_of(line):
    """The worker a user line names: the brief it points to, else its `[<name>]`; None when it names no brief."""
    path = BRIEF_PATH.search(line)
    if not path:
        return None
    bracket = TASK_NAME.match(line)
    return owners.brief_worker(brief_lines(path.group(1))) or (bracket.group(1) if bracket else None)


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


def log_lines(path, texts):
    return (t for rec in sessions.records(path) for t in texts(rec))


def varint(data, i):
    value = shift = 0
    while i < len(data):
        b = data[i]
        value, shift, i = value | (b & 0x7F) << shift, shift + 7, i + 1
        if not b & 0x80:
            return value, i
    raise ValueError("truncated varint")


def length_delimited(data, i, out):
    size, i = varint(data, i)
    out.append(data[i:i + size])
    return i + size


WIRE = {0: lambda data, i, out: varint(data, i)[1], 1: lambda data, i, out: i + 8, 2: length_delimited,
        5: lambda data, i, out: i + 4}   # protobuf wire type: read past the value


def proto_fields(data):
    """The length-delimited fields of a protobuf message, in order; ValueError when data is not one."""
    i, out = 0, []
    while i < len(data):
        key, i = varint(data, i)
        if key & 7 not in WIRE:
            raise ValueError("not a message")
        i = WIRE[key & 7](data, i, out)
    if i != len(data):
        raise ValueError("overrun")
    return out


def proto_texts(data):
    """Every UTF-8 text in a protobuf message, nested ones included, in order."""
    try:
        fields = proto_fields(data)
    except ValueError:
        fields = []
    for field in fields:
        try:
            yield field.decode("utf-8")
        except UnicodeDecodeError:
            pass
        yield from proto_texts(field)


def agy_lines(path):
    """The texts of an agy conversation's user inputs, in order (the -i instruction included)."""
    try:
        db = sqlite3.connect(f"file:{urllib.parse.quote(path)}?mode=ro", uri=True)
        try:
            rows = db.execute("SELECT step_payload FROM steps WHERE step_type = ? ORDER BY idx",
                              (AGY_USER_INPUT,)).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return
    for (payload,) in rows:
        if isinstance(payload, bytes):
            yield from proto_texts(payload)


def first_name(lines):
    """The name of the first typed line that names a brief: start.py may send post-start prompts before it."""
    return next((n for n in map(name_of, filter(typed, lines)) if n), None)


def found_sessions(d):
    """[(agent, store entry, name)] of every session in d, oldest first."""
    out = [("claude", s, first_name(log_lines(s["path"], claude_texts))) for s in sessions.claude_sessions(d)]
    out += [("codex", s, first_name(log_lines(s["path"], codex_texts))) for s in sessions.codex_sessions(d)]
    out += [("agy", s, first_name(agy_lines(s["path"]))) for s in sessions.agy_sessions(d)]
    return sorted(out, key=lambda x: (os.path.getmtime(x[1]["path"]), x[1]["path"]))


def run_text(cmd):
    """The command's stdout; Failed if it cannot run or exits non-zero (its stderr)."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Failed(f"{' '.join(cmd)} failed: {e}") from e
    if p.returncode != 0:
        raise Failed(f"{' '.join(cmd)} exited {p.returncode}:\n{p.stderr.strip()}")
    return p.stdout


def cutoff(now):
    return (now.astimezone(datetime.timezone.utc) - datetime.timedelta(days=MIN_AGE_DAYS)).isoformat(
        timespec="seconds").replace("+00:00", "Z")


def resolve_version(now):
    if not shutil.which("npx"):
        raise Failed("npx not found: cost.py runs ccusage through npx, so it needs Node on PATH (nothing else to "
                     "install)")
    cmd = ["npx", "-y", f"--before={cutoff(now)}", "ccusage@latest", "--version"]
    out = run_text(cmd)
    match = VERSION_LINE.search(out.strip())
    if not match:
        raise Failed(f"{' '.join(cmd)} printed no ccusage version: {out.strip()!r}")
    return match.group(1)


def ccusage(version, offline=True):
    """ccusage's JSON listing of every session it can price, from its built-in table or (offline=False) online."""
    cmd = ["npx", "-y", f"ccusage@{version}", "session", "--json", *(["--offline"] if offline else [])]
    out = run_text(cmd)
    try:
        return json.loads(out)
    except ValueError as e:
        raise Failed(f"{' '.join(cmd)} printed no JSON: {e}") from e


def store_key(agent, found):
    """The last part of ccusage's period for a store session: the id, or for codex the rollout file's name."""
    return os.path.basename(found["path"])[:-len(".jsonl")] if agent == "codex" else found["id"]


def validate_missing_pricing(missing, where):
    if not isinstance(missing, bool):
        raise Failed(f"{where}.missingPricing must be bool")


def validate_breakdown(model, where):
    if not isinstance(model, dict):
        raise Failed(f"{where} must be an object")
    for field, types in BREAKDOWN_TYPES.items():
        if type(model.get(field)) not in types:
            expected = " or ".join(t.__name__ for t in types)
            raise Failed(f"{where}.{field} must be {expected}")
    validate_missing_pricing(model.get("missingPricing", False), where)


def row_key(row, version):
    agent, period = row["agent"], row.get("period")
    where = f"ccusage@{version} {agent} row period {period!r}"
    if not isinstance(period, str):
        raise Failed(f"{where}: period must be a string")
    models = row.get("modelBreakdowns")
    if not isinstance(models, list):
        raise Failed(f"{where}: modelBreakdowns must be a list")
    for i, model in enumerate(models):
        validate_breakdown(model, f"{where}: modelBreakdowns[{i}]")
    return AGENTS[agent], period.rsplit("/", 1)[-1]


def labeled_rows(data, version):
    """The listing's rows with string agent labels; Failed when the listing has another shape."""
    if not isinstance(data, dict):
        raise Failed(f"ccusage@{version} printed {type(data).__name__}, not a JSON object")
    if not isinstance(data.get("session"), list):
        raise Failed(f"ccusage@{version} printed no `session` list: keys {sorted(data)}")
    return (row for row in data["session"] if isinstance(row, dict) and isinstance(row.get("agent"), str))


def priced(data, version, agents):
    """{(agent, key): list of ccusage rows} for the agents cost.py reads; Failed on a changed listing shape."""
    labels, valid_labels, table = set(), set(), {}
    for row in labeled_rows(data, version):
        label = row["agent"]
        labels.add(label)
        if label in AGENTS:
            key = row_key(row, version)
            table.setdefault(key, []).append(row)
            if re.fullmatch(STORE_KEYS[label], key[1], re.ASCII):
                valid_labels.add(label)
    missing = {label for label, agent in AGENTS.items() if agent in agents} - valid_labels
    if missing:
        raise Failed(f"ccusage@{version} has no rows for {', '.join(sorted(missing))} with the expected period form; "
                     f"agent labels: {sorted(labels)}")
    return table


def has_claude_session(folder, filename):
    # A case-insensitive file lookup can match a different ccusage period.
    return os.path.isfile(os.path.join(folder, filename)) and filename in os.listdir(folder)


def check_claude_key(path, key):
    projects = os.path.dirname(os.path.dirname(path))
    filename = f"{key}.jsonl"
    try:
        with os.scandir(projects) as entries:
            folders = sorted(e.path for e in entries if has_claude_session(e.path, filename))
    except OSError as e:
        raise Failed(f"cannot check Claude session key {key!r} in {projects}: {e}") from e
    if len(folders) > 1:
        raise Failed(f"ambiguous Claude session key {key!r}: found in project folders {folders}")


def listed_row(table, found, version):
    key = store_key(found[0], found[1])
    if found[0] == "claude":
        check_claude_key(found[1]["path"], key)
    rows = table.get((found[0], key), [])
    if len(rows) > 1:
        row = rows[1]
        raise Failed(f"ccusage@{version} {row['agent']} row period {row['period']!r}: duplicate store key {key!r}")
    return rows[0] if rows else {}


def breakdowns(row):
    return row.get("modelBreakdowns", [])


def model_entry(m):
    tokens = {k: m[f] for k, f in FIELDS.items()}
    return {"model": m["modelName"], **tokens, "usd": money(m["cost"])}


def money(x):
    return round(x or 0, 6)


def model_totals(rows):
    totals = {}
    for m in rows:
        t = totals.setdefault(m["model"], {"model": m["model"], **dict.fromkeys(TOKENS, 0), "usd": 0})
        for k in [*TOKENS, "usd"]:
            t[k] += m[k]
    return [dict(t, usd=money(t["usd"])) for t in totals.values()]


def unpriced_in(sessions_rows):
    return {m["modelName"] for _, rows in sessions_rows for m in rows if m.get("missingPricing")}


def priced_rows(found, table, version):
    """[(found session, its modelBreakdowns rows)] from a priced listing."""
    return [(f, breakdowns(listed_row(table, f, version))) for f in found]


def reprice_models(rows, online):
    """(breakdowns, model names newly priced online) for one session."""
    out, models = [], set()
    for model in rows:
        if model.get("missingPricing"):
            model = online.get(model["modelName"], model)
            if not model.get("missingPricing"):
                models.add(model["modelName"])
        out.append(model)
    return out, models


def reprice(sessions_rows, online, version):
    """(sessions with missing breakdowns repriced, models newly priced online)."""
    out, models = [], set()
    for f, rows in sessions_rows:
        there = {m["modelName"]: m for m in breakdowns(listed_row(online, f, version))}
        entries, newly_priced = reprice_models(rows, there)
        out.append((f, entries))
        models.update(newly_priced)
    return out, sorted(models)


def online_prices(sessions_rows, version, agents):
    """(rows, pricing object), repricing models the built-in table lacks when the online command returns JSON.
    Keeps the built-in rows and warns on stderr if the online command fails."""
    pricing = {"table": f"ccusage {version} built-in", "online": [], "online_at": None}
    missing = unpriced_in(sessions_rows)
    if not missing:
        return sessions_rows, pricing
    at = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    try:
        data = ccusage(version, offline=False)
    except Failed as e:
        print(f"warning: no online prices for {', '.join(sorted(missing))}, kept offline costs: {e}", file=sys.stderr)
        return sessions_rows, pricing
    rows, models = reprice(sessions_rows, priced(data, version, agents), version)
    pricing.update(online=models, online_at=at)
    return rows, pricing


def report(d, version, sessions_rows, pricing):
    out = []
    for (agent, s, name), rows in sessions_rows:
        out.append({"name": name, "agent": agent, "session": s["id"], "models": [model_entry(m) for m in rows],
                    "usd": money(sum(m["cost"] for m in rows))})
    return {"ccusage": version, "pricing": pricing,
            "dir": d, "sessions": out, "models": model_totals([m for s in out for m in s["models"]]),
            "usd": money(sum(s["usd"] for s in out)), "unpriced": sorted(unpriced_in(sessions_rows))}


def table(result):
    """Group sessions before rounding so each name's subtotal uses the reported amounts."""
    def aligned(rows, text_columns):
        widths = [max(map(len, column)) for column in zip(*rows)]
        for row in rows:
            labels = [value.ljust(width) for value, width in zip(row[:text_columns], widths)]
            numbers = [value.rjust(width) for value, width in zip(row[text_columns:], widths[text_columns:])]
            yield "  ".join(labels + numbers)

    pricing = result["pricing"]
    lines = [result["dir"], f"Total USD: {result['usd']:.4f}", f"ccusage {result['ccusage']}",
             f"Price table: {pricing['table']}"]
    if pricing["online"]:
        lines.append(f"Online: {', '.join(pricing['online'])} at {pricing['online_at']}")
    if result["unpriced"]:
        lines.append("Unpriced: " + ", ".join(result["unpriced"]))

    groups = {}
    for session in result["sessions"]:
        groups.setdefault(session["name"], []).append(session)
    rows = [("Name", "Agent", "Session", "USD")]
    for name, group in groups.items():
        for session in group:
            rows.append((name or "-", session["agent"], session["session"], f"{session['usd']:.4f}"))
        if name:
            subtotal = sum(session["usd"] for session in group)
            rows.append((name, "Subtotal", "", f"{subtotal:.4f}"))
    lines.append("")
    lines.extend(aligned(rows, 3))

    models = [("Model", *TOKENS, "USD")]
    for model in result["models"]:
        models.append((model["model"], *(f"{model[k]:,}" for k in TOKENS), f"{model['usd']:.4f}"))
    lines.append("")
    lines.extend(aligned(models, 1))
    return "\n".join(lines)


def count(d):
    version = resolve_version(datetime.datetime.now(datetime.timezone.utc))
    found = found_sessions(d)
    agents = {f[0] for f in found}
    table = priced(ccusage(version), version, agents) if found else {}
    return report(d, version, *online_prices(priced_rows(found, table, version), version, agents))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--name")
    g.add_argument("--dir")
    p.add_argument("--table", action="store_true", help="print aligned session and model costs")
    try:
        a = p.parse_args()
    except SystemExit as e:   # argparse exits 2 on bad arguments; this script's contract is 1
        raise SystemExit(1 if e.code else 0) from e
    try:
        d = os.path.abspath(a.dir) if a.dir is not None else worker_dir(a.name)
        if not d:
            raise Failed(f"nothing names worker {a.name}: no agents.json entry and no brief with its directory")
        result = count(os.path.abspath(d))
    except Failed as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    print(table(result) if a.table else json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
