"""The shared setup of the workers.py tests: a temporary DATA_DIR, throwaway git repositories and a fake `herdr` on
PATH, with helpers that make worker worktrees, their briefs and their place in herdr."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import brief_files
from skill_paths import SCRIPT, SKILL_DIR, python_dir

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
RUNS_PY = os.path.join(SCRIPTS, "workers.py")

# A fake herdr: logs every call to $CALLS. `worktree list --cwd R` lists R's real linked worktrees, open as the
# workspace $OPEN_WS ({path: workspace}) names. $TABS ([{"tab_id", "label", "cwd", "agent_status", "focused"}], pane
# `<ws>:p<n>` for tab `<ws>:t<n>`) answers `tab list`, `pane list` and `tab get`; `workspace get` reports $WS_STATUS
# (default idle), per workspace $WS_STATUS_MAP ({workspace: status or null}), focused when listed in $FOCUSED_WS.
# `agent list` reports $AGENTS. $HERDR_DOWN makes every call print something that is not JSON.
# $AGENT_GET_ERROR fails a single command family while the scan can still reach herdr.
FAKE_HERDR = r"""#!/usr/bin/env python3
import json, os, subprocess, sys
args = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(json.dumps(args) + "\n")
if os.environ.get("HERDR_DOWN"):
    print("herdr: cannot connect to the server"); sys.exit(1)
def out(result):
    print(json.dumps({"id": "x", "result": result})); sys.exit(0)
def err(code):
    print(json.dumps({"id": "x", "error": {"code": code}}), file=sys.stderr); sys.exit(1)
cmd = args[:2]
tabs = json.loads(os.environ.get("TABS") or "[]")
pane = lambda t: t["tab_id"].replace(":t", ":p")
if cmd == ["tab", "get"]:
    t = next((t for t in tabs if t["tab_id"] == args[2]), None)
    if not t:
        err("tab_not_found")
    out({"tab": {"tab_id": t["tab_id"], "label": t["label"], "agent_status": t.get("agent_status", "idle"),
                 "focused": t.get("focused", False)}})
if cmd == ["tab", "list"]:
    out({"tabs": [{"tab_id": t["tab_id"], "label": t["label"]} for t in tabs]})
if cmd == ["pane", "list"]:
    out({"panes": [{"pane_id": pane(t), "tab_id": t["tab_id"], "workspace_id": t["tab_id"].split(":")[0],
                    "cwd": t["cwd"]} for t in tabs]})
if cmd == ["workspace", "get"]:
    by_ws = json.loads(os.environ.get("WS_STATUS_MAP") or "{}")
    status = by_ws[args[2]] if args[2] in by_ws else os.environ.get("WS_STATUS", "idle")
    out({"workspace": {"workspace_id": args[2], "agent_status": status,
                       "focused": args[2] in os.environ.get("FOCUSED_WS", "").split()}})
if cmd == ["agent", "list"]:   # $AGENTS: [{"pane_id", "tab_id", "workspace_id", "cwd", "agent_status", "name"?}]
    out({"agents": json.loads(os.environ.get("AGENTS") or "[]")})
if cmd == ["agent", "get"]:
    if os.environ.get("AGENT_GET_ERROR"):
        err(os.environ["AGENT_GET_ERROR"])
    agent = next((a for a in json.loads(os.environ.get("AGENTS") or "[]") if a.get("name") == args[2]), None)
    if not agent:
        err("agent_not_found")
    # Reopening clues are collected first. The next get decides whether the prompt runs.
    if os.environ.get("PARTIAL_OWNER"):
        with open(os.environ["CALLS"]) as log:
            if sum(json.loads(line)[:2] == cmd for line in log) == 2:
                agent.pop("cwd")
    out({"agent": agent})
if cmd == ["pane", "read"]:
    sys.exit(0)
if cmd == ["agent", "prompt"]:
    out({"type": "ok"})
if cmd == ["pane", "get"]:
    for t in tabs:
        if pane(t) == args[2] and "tokens" in t:
            out({"pane": {"tokens": t["tokens"]}})
    import time
    values = {"kind": os.environ.get("TURN_KIND", "result"), "seq": str(time.monotonic_ns() // 1000)}
    if os.environ.get("TURN_REASON"):
        values = {"stop": os.environ["TURN_REASON"], "stop_seq": values["seq"]}
    # A settled step leaves one report on the worker pane.
    seq = values.get("seq") or values["stop_seq"]
    out({"pane": {"agent_status": "idle", "tokens": {f"hpw_{seq}_{key}": value for key, value in values.items()}}})
if cmd == ["pane", "report-metadata"]:
    if not {"--token", "--clear-token", "--state-label", "--clear-state-labels"}.intersection(args[3:]):
        print("missing metadata field to set or clear", file=sys.stderr)
        sys.exit(2)
    pane_id = args[2]
    if not any(pane(t) == pane_id for t in tabs):
        error = {"code": "pane_not_found", "message": f"pane {pane_id} not found"}
        print(json.dumps({"error": error, "id": "cli:request"}, separators=(",", ":")), file=sys.stderr)
        sys.exit(1)
    sys.exit(0)
if cmd == ["tab", "close"]:
    if os.environ.get("TAB_CLOSE_FAIL"):
        err("tab_close_failed")
    out({"type": "ok"})
if cmd == ["worktree", "remove"]:
    if os.environ.get("REMOVE_FAIL"):
        err("remove_failed")
    opened = json.loads(os.environ.get("OPEN_WS") or "{}")
    path = next(p for p, ws in opened.items() if ws == args[args.index("--workspace") + 1])
    result = subprocess.run(["git", "-C", path, "worktree", "remove", path], capture_output=True, text=True)
    if result.returncode:
        err("git_failed")
    out({"type": "ok"})
if cmd == ["worktree", "list"]:
    root = args[args.index("--cwd") + 1]
    listed = subprocess.run(["git", "-C", root, "worktree", "list", "--porcelain"], capture_output=True, text=True)
    paths = [l[len("worktree "):] for l in listed.stdout.splitlines() if l.startswith("worktree ")]
    open_ws = json.loads(os.environ.get("OPEN_WS") or "{}")
    out({"worktrees": [{"path": p, "is_linked_worktree": i > 0, "open_workspace_id": open_ws.get(p)}
                       for i, p in enumerate(paths)]})
err("unsupported")
"""


class RunsCase(unittest.TestCase):
    """No tests of its own: test_workers.py and test_runs_work.py build on it."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        bin_dir = os.path.join(self.tmp, "bin")
        os.makedirs(bin_dir)
        with open(os.path.join(bin_dir, "herdr"), "w") as f:
            f.write(FAKE_HERDR.replace("/usr/bin/env python3", sys.executable, 1))
        os.chmod(os.path.join(bin_dir, "herdr"), 0o755)
        self.calls_file = os.path.join(self.tmp, "calls.jsonl")
        empty = os.path.join(self.tmp, "gitconfig")
        with open(empty, "w") as f:
            f.write("[core]\n\tlogAllRefUpdates = true\n")
        self.data = os.path.join(self.tmp, "data")
        self.env = dict(os.environ, UV_PYTHON_INSTALL_DIR=python_dir(),
                        HERDR_SKILLS_DATA_HOME=self.data, CALLS=self.calls_file,
                        PATH=bin_dir + os.pathsep + os.environ["PATH"], GIT_CONFIG_GLOBAL=empty,
                        GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", HOME=self.tmp,
                        HERDR_PW_AGY_SETTINGS=os.path.join(self.tmp, "agy-settings.json"))
        for k in ("HERDR_DOWN", "WS_STATUS", "WS_STATUS_MAP", "FOCUSED_WS", "TABS", "OPEN_WS", "AGENTS",
                  "CLAUDE_CONFIG_DIR", "CODEX_HOME", "AGENT_GET_ERROR", "TURN_KIND", "TURN_REASON", "PARTIAL_OWNER"):
            self.env.pop(k, None)
        self.tabs, self.open_ws = [], {}
        self.repo = self.make_repo("repo")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- helpers -------------------------------------------------------------------------------------------------

    def runs(self, *args, ok=True, tabs=(), **env):
        env = dict(self.env, TABS=json.dumps(self.tabs + list(tabs)), OPEN_WS=json.dumps(self.open_ws), **env)
        r = subprocess.run([*SCRIPT, RUNS_PY, *args], capture_output=True, text=True, env=env, check=False)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)
        self.assertNotEqual(r.returncode, 0)
        return r.stderr

    def git(self, *args, cwd=None, **env):
        return subprocess.run(["git", "-C", cwd or self.repo, *args], capture_output=True, text=True, check=True,
                              env=dict(self.env, **env)).stdout.strip()

    def make_repo(self, name):
        path = os.path.join(self.tmp, name)
        subprocess.run(["git", "init", "-q", "-b", "main", path], check=True, env=self.env)
        self.write(path, "a", "a\n")
        self.git("add", "a", cwd=path)
        self.git("commit", "-q", "-m", "init", cwd=path)
        return path

    def write(self, cwd, path, text):
        with open(os.path.join(cwd, path), "w") as f:
            f.write(text)

    def commit(self, cwd, path, text, **env):
        self.write(cwd, path, text)
        self.git("add", path, cwd=cwd)
        self.git("commit", "-q", "-m", f"change {path}", cwd=cwd, **env)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def brief(self, name, wt, branch, **kw):
        """A brief as start.py finalizes it: its Repository line names this test's repository unless `repository`
        says otherwise (None: a brief from before that line)."""
        kw.setdefault("repository", self.repo)
        return brief_files.write_brief(self.data, name, wt, branch, **kw)

    def place(self, name, wt, placement, **where):
        """Place a worker in herdr: its workspace (`workspace`, default w1, with its tab `<workspace>:t1`), a tab
        (`tab`, default `<workspace>:t5`) or nowhere (None)."""
        workspace = where.get("workspace", "w1")
        if placement == "workspace":
            self.open_ws[wt] = workspace
            self.tabs.append({"tab_id": f"{workspace}:t1", "label": name, "cwd": wt})
        elif placement == "tab":
            self.tabs.append({"tab_id": where.get("tab") or f"{workspace}:t5", "label": name, "cwd": wt})

    def worker(self, name="w", repo=None, placement="workspace", **kw):
        """A linked worktree on a new branch `name` from `start` (default main), named by a brief unless
        `brief=False` (other keywords go to the brief), placed by place() (`workspace`, `tab`)."""
        repo = repo or self.repo
        wt = os.path.join(self.tmp, f"{os.path.basename(repo)}-{name}")
        self.git("worktree", "add", "-q", "-b", name, wt, kw.pop("start", "main"), cwd=repo)
        where = {k: kw.pop(k) for k in ("workspace", "tab") if k in kw}
        if kw.pop("brief", True):
            self.brief(name, wt, name, **dict({"repository": repo}, **kw))
        self.place(name, wt, placement, **where)
        return wt

    def scan(self, *args, **env):
        return self.runs("scan", *(args or ("--root", self.repo)), **env)

    def show(self, name=None, **env):
        return self.runs("show", "--root", self.repo, *(["--name", name] if name else []), **env)

    def entry(self, name="w", *args, **env):
        out = self.scan(*args, **env)
        hits = [w for w in out["workers"] if w["name"] == name]
        self.assertEqual(len(hits), 1, out)
        return hits[0]

    def called(self, *prefix):
        if not os.path.exists(self.calls_file):
            return []
        with open(self.calls_file) as f:
            calls = [json.loads(line) for line in f if line.strip()]
        return [c for c in calls if c[:len(prefix)] == list(prefix)]

    def remove(self, wt, repo=None):
        self.git("worktree", "remove", wt, cwd=repo)
        self.open_ws.pop(wt, None)
        self.tabs = [t for t in self.tabs if t["cwd"] != wt]
