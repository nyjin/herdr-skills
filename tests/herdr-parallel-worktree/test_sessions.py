"""Tests for scripts/sessions.py with a temporary home holding the three agents' session stores and
fake_herdr.py as herdr. Nothing here reads the real stores or asks the real herdr.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
SESSIONS_PY = os.path.join(SKILL_DIR, "scripts", "sessions.py")
import brief_files
import fake_herdr
import session_stores


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.stores = session_stores.Stores(self.home)
        self.data = os.path.join(self.tmp, "data")
        self.fake = os.path.join(self.tmp, "fake")
        self.dir = os.path.join(self.tmp, "repo", ".worktrees", "w1")   # need not exist: a cleaned worker's
        for d in (self.home, self.fake, os.path.join(self.data, "herdr-parallel-worktree")):
            os.makedirs(d)
        fake_herdr.install(os.path.join(self.tmp, "bin"))
        self.env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        self.env.update(HOME=self.home, HERDR_SKILLS_DATA_HOME=self.data, FAKE_HERDR_DIR=self.fake,
                        FAKE_HERDR_AGENTS="[]", PATH=os.path.join(self.tmp, "bin") + os.pathsep + os.environ["PATH"])

    def claude_session(self, sid, mtime, cwd=None):
        self.stores.claude_session(cwd or self.dir, sid, mtime)

    def herdr_agents(self, *agents):
        self.env["FAKE_HERDR_AGENTS"] = json.dumps(list(agents))

    def run_sessions(self, *args):
        p = subprocess.run([sys.executable, SESSIONS_PY, *args], capture_output=True, text=True, env=self.env, check=False)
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
        self.stores.codex_rollout("mine", self.dir, 1000, [{"type": "x"}])
        self.stores.codex_rollout("theirs", self.dir + "-other", 2000)
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["session"]["id"], e["session"]["source"], e["resume"]),
                         ("mine", "store", "codex resume mine"))

    def agy_conversation(self, cid, workspace, mtime):
        self.stores.agy_conversation(cid, workspace, mtime)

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
        # The new owner's store and directory come from the newest brief, even after its tab closes.
        brief_files.write_brief(self.data, "w1", workdir=self.dir + "-tab", mode="dir", agent="claude", mtime=3)
        self.claude_session("t", 1000, cwd=self.dir + "-tab")
        [e] = self.run_sessions("--name", "w1")
        self.assertEqual((e["dir"], e["session"]["id"]), (self.dir + "-tab", "t"))

    def test_unavailable_herdr_is_not_an_ended_worker(self):
        brief_files.write_brief(self.data, "w1", self.dir, "w1")
        self.env.pop("FAKE_HERDR_AGENTS")
        self.env["FAKE_HERDR_AGENT_GET"] = "unavailable"
        result = subprocess.run([sys.executable, SESSIONS_PY, "--name", "w1"], capture_output=True,
                                text=True, env=self.env, check=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("unavailable", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_settings_come_from_the_newest_session(self):
        from hpw.state import sessions
        self.stores.claude_session(self.dir, "a", 1000, [
            {"type": "user"}, {"type": "assistant", "requestedModel": "opus", "effort": "high"},
            {"type": "assistant", "requestedModel": "opus", "effort": "medium"}])
        self.stores.codex_rollout("c1", self.dir, 2000,
                                     [{"type": "turn_context", "payload": {"model": "gpt-x", "effort": "high"}}])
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
