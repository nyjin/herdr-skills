"""Tests for session lookup with a temporary home holding all three session stores."""
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

import session_stores
import skill_paths  # noqa: F401
from hpw.state import sessions


class SessionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.stores = session_stores.Stores(self.home)
        self.dir = os.path.join(self.tmp, "repo", ".worktrees", "w1")
        env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        store_env = patch.dict(os.environ, dict(env, HOME=self.home), clear=True)
        store_env.start()
        self.addCleanup(store_env.stop)

    def claude_session(self, sid, mtime, cwd=None):
        self.stores.claude_session(cwd or self.dir, sid, mtime)

    def test_claude_store_newest_session(self):
        self.claude_session("old", 1000)
        self.claude_session("new", 2000)
        self.claude_session("elsewhere", 3000, cwd=self.dir + "-other")
        [e] = sessions.judge("w1", "claude", "idle", self.dir)
        self.assertEqual((e["name"], e["agent"], e["status"], e["dir"]), ("w1", "claude", "idle", self.dir))
        self.assertEqual((e["session"]["id"], e["session"]["source"]), ("new", "store"))
        self.assertEqual(e["resume"], "claude --resume new")

    def test_codex_store_matches_cwd(self):
        self.stores.codex_rollout("mine", self.dir, 1000, [{"type": "x"}])
        self.stores.codex_rollout("theirs", self.dir + "-other", 2000)
        [e] = sessions.judge("w1", "codex", "ended", self.dir)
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
        [e] = sessions.judge(None, None, None, self.dir)
        self.assertEqual((e["agent"], e["status"], e["session"]["id"], e["session"]["source"], e["resume"]),
                         ("agy", None, "c2", "store", "agy --conversation c2"))

    def test_working_reads_no_store(self):
        self.claude_session("s", 1000)
        self.assertEqual(sessions.judge("w1", "claude", "working", self.dir),
                         [{"name": "w1", "agent": "claude", "status": "working", "dir": self.dir}])

    def test_herdr_session_wins(self):
        self.claude_session("from-store", 1000)
        [e] = sessions.judge("w1", "claude", "idle", self.dir, {"value": "from-herdr"})
        self.assertEqual((e["session"]["id"], e["session"]["source"]), ("from-herdr", "herdr"))

    def test_settings_come_from_the_newest_session(self):
        self.stores.claude_session(self.dir, "a", 1000, [
            {"type": "user"}, {"type": "assistant", "requestedModel": "opus", "effort": "high"},
            {"type": "assistant", "requestedModel": "opus", "effort": "medium"}])
        self.stores.codex_rollout("c1", self.dir, 2000,
                                     [{"type": "turn_context", "payload": {"model": "gpt-x", "effort": "high"}}])
        self.assertEqual(sessions.settings(self.dir), ("codex", "gpt-x", "high"))      # the newer store
        self.assertEqual(sessions.settings(self.dir, "claude"), ("claude", "opus", "medium"))
        self.assertEqual(sessions.settings(self.dir + "-none", "agy"), ("agy", None, None))


if __name__ == "__main__":
    unittest.main()
