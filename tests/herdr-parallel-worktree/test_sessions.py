"""Tests for scripts/sessions.py with a temporary home holding the three agents' session stores and
tests/fake_herdr.py as herdr. Nothing here reads the real stores or asks the real herdr.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
SESSIONS_PY = os.path.join(SKILL_DIR, "scripts", "sessions.py")
sys.path.insert(0, HERE)
import brief_files  # noqa: E402
import fake_herdr  # noqa: E402


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.data = os.path.join(self.tmp, "data")
        self.fake = os.path.join(self.tmp, "fake")
        self.dir = os.path.join(self.tmp, "repo", ".worktrees", "w1")   # need not exist: a cleaned worker's
        for d in (self.home, self.fake, os.path.join(self.data, "herdr-parallel-worktree")):
            os.makedirs(d)
        fake_herdr.install(os.path.join(self.tmp, "bin"))
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        self.env.update(HOME=self.home, HERDR_SKILLS_DATA_HOME=self.data, FAKE_HERDR_DIR=self.fake,
                        FAKE_HERDR_AGENTS="[]", PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"])

    def write(self, rel, lines, mtime=None):
        path = os.path.join(self.home, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("".join(json.dumps(l) + "\n" for l in lines))
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def claude_session(self, sid, mtime, cwd=None):
        folder = re.sub(r"[^A-Za-z0-9]", "-", cwd or self.dir)
        self.write(f".claude/projects/{folder}/{sid}.jsonl", [{"type": "user"}], mtime)

    def herdr_agents(self, *agents):
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(list(agents))

    def record(self, filename, data):
        with open(os.path.join(self.data, "herdr-parallel-worktree", filename), "w") as f:
            json.dump(data, f)

    def run_sessions(self, *args):
        p = subprocess.run([sys.executable, SESSIONS_PY, *args], capture_output=True, text=True, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_claude_store_newest_session(self):
        self.herdr_agents({"name": "w1", "agent": "claude", "agent_status": "idle", "cwd": self.dir})
        self.claude_session("old", 1000)
        self.claude_session("new", 2000)
        self.claude_session("elsewhere", 3000, cwd=self.dir + "-other")
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["name"], e["agent"], e["status"], e["dir"]), ("w1", "claude", "idle", self.dir))
        self.assertEqual((e["session"]["id"], e["session"]["source"]), ("new", "store"))
        self.assertEqual(e["resume"], "claude --resume new")

    def test_codex_store_matches_cwd(self):
        self.herdr_agents({"name": "w1", "agent": "codex", "agent_status": "done", "cwd": self.dir,
                           "agent_session": None})
        meta = lambda sid, cwd: [{"type": "session_meta", "payload": {"id": sid, "cwd": cwd}}, {"type": "x"}]
        self.write(".codex/sessions/2026/12/11/rollout-a.jsonl", meta("mine", self.dir), 1000)
        self.write(".codex/sessions/2026/12/12/rollout-b.jsonl", meta("theirs", self.dir + "-other"), 2000)
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["session"]["id"], e["session"]["source"], e["resume"]),
                         ("mine", "store", "codex resume mine"))

    def agy_conversation(self, cid, workspace, mtime):
        path = os.path.join(self.home, ".gemini", "antigravity-cli", "conversations", f"{cid}.db")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE trajectory_metadata_blob (id text, data blob)")
        db.execute("INSERT INTO trajectory_metadata_blob VALUES ('m', ?)", (b"\x0a\x12" + workspace.encode() + b"\x12\x00",))
        db.commit()
        db.close()
        os.utime(path, (mtime, mtime))

    def test_agy_store_by_dir_without_herdr_agent(self):
        self.agy_conversation("c1", self.dir, 1000)
        self.agy_conversation("c2", self.dir, 2000)
        self.agy_conversation("c3", self.dir + "b", 3000)            # /x/w1b is not /x/w1
        self.agy_conversation("c4", self.dir + "/sub", 4000)         # nor a directory inside it
        # no herdr agent and no record: every store is read, and only agy has a session here
        [e] = self.run_sessions("--dir", self.dir)
        self.assertEqual((e["agent"], e["status"], e["session"]["id"], e["session"]["source"], e["resume"]),
                         ("agy", None, "c2", "store", "agy --conversation c2"))

    def test_working_reads_no_store(self):
        self.herdr_agents({"name": "w1", "agent": "claude", "agent_status": "working", "cwd": self.dir})
        self.claude_session("s", 1000)
        self.assertEqual(self.run_sessions("--name", "w1"),
                         [{"name": "w1", "agent": "claude", "status": "working", "dir": self.dir}])

    def test_herdr_session_wins(self):
        self.herdr_agents({"name": "w1", "agent": "claude", "agent_status": "idle", "cwd": self.dir,
                           "agent_session": {"agent": "claude", "kind": "id", "source": "herdr:claude",
                                             "value": "from-herdr"}})
        self.claude_session("from-store", 1000)
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["session"]["id"], e["session"]["source"]), ("from-herdr", "herdr"))

    def test_no_herdr_agent_uses_the_record(self):
        # the newest brief naming the worker gives its worktree; its agent is the store's that has a session there
        brief_files.write_brief(self.data, "w1", "/elsewhere", "w1", mtime=1, file="w1-old.md")
        brief_files.write_brief(self.data, "w1", self.dir, "w1", mtime=2)
        self.claude_session("s", 1000)
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["name"], e["agent"], e["status"], e["dir"], e["session"]["id"]),
                         ("w1", "claude", None, self.dir, "s"))
        self.assertEqual(set(e["session"]), {"id", "source", "updated_at"})
        # agents.json, which every start writes, comes before the briefs
        self.record("agents.json", {"w1": {"name": "w1", "home": self.dir + "-tab", "agent": "claude"}})
        self.claude_session("t", 1000, cwd=self.dir + "-tab")
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["dir"], e["session"]["id"]), (self.dir + "-tab", "t"))

    def test_settings_come_from_the_newest_session(self):
        sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
        import sessions
        folder = re.sub(r"[^A-Za-z0-9]", "-", self.dir)
        self.write(f".claude/projects/{folder}/a.jsonl", [
            {"type": "user"}, {"type": "assistant", "requestedModel": "opus", "effort": "high"},
            {"type": "assistant", "requestedModel": "opus", "effort": "medium"}], 1000)
        self.write(".codex/sessions/2026/12/15/rollout-x.jsonl", [
            {"type": "session_meta", "payload": {"id": "c1", "cwd": self.dir}},
            {"type": "turn_context", "payload": {"model": "gpt-x", "effort": "high"}}], 2000)
        old = {k: os.environ.pop(k, None) for k in ("HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        os.environ["HOME"] = self.home
        try:
            self.assertEqual(sessions.settings(self.dir), ("codex", "gpt-x", "high"))      # the newer store
            self.assertEqual(sessions.settings(self.dir, "claude"), ("claude", "opus", "medium"))
            self.assertEqual(sessions.settings(self.dir + "-none", "agy"), ("agy", None, None))
        finally:
            os.environ.update({k: v for k, v in old.items() if v is not None})


if __name__ == "__main__":
    unittest.main()
