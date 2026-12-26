"""Turn selection in temporary agent stores. No real agent or herdr is contacted."""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from session_stores import Stores
from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import replies
from hooks import report


class ReplyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        env = patch.dict(os.environ, {"HOME": self.home, "TMPDIR": self.home, "CLAUDE_CONFIG_DIR": "", "CODEX_HOME": ""})
        env.start()
        self.addCleanup(env.stop)
        self.store = Stores(self.home)

    def lookup(self, kind, tokens, agent_session=None):
        return replies.lookup({"agent": kind, "home": self.home}, {"agent_session": agent_session}, tokens)

    def test_shared_directory_prefers_agent_session_then_marker_then_directory(self):
        for sid, modified in (("owner", 1), ("reviewer", 2)):
            self.store.claude_session(self.home, sid, modified, [
                {"type": "assistant", "message": {"content": sid + " reply"}}])
        marker = {"hpw_live": "owner"}
        for tokens, session, expected in ((marker, None, "owner"), (marker, {"value": "reviewer"}, "reviewer"),
                                          ({}, None, "reviewer")):
            with self.subTest(tokens=tokens, session=session):
                out = self.lookup("claude", tokens, session)
                self.assertEqual((out["session"], out["reply"]), (expected, expected + " reply"))

    def test_missing_marked_session_cannot_take_a_siblings_reply(self):
        self.store.codex_rollout("reviewer", self.home, 1, [
            {"payload": {"type": "task_complete", "last_agent_message": "unrelated"}}])
        out = self.lookup("codex", {"hpw_live": "owner"})
        self.assertEqual((out["session"], out["reply"]), ("owner", None))

    def test_agy_first_stop_owns_the_declaring_turn_even_when_a_later_turn_appends(self):
        path = self.store.write_jsonl("logs/agy.jsonl", [
            {"type": "PLANNER_RESPONSE", "content": "earlier"},
            {"type": "PLANNER_RESPONSE", "content": "declared", "input_tokens": 4}])
        values = {"hpw_live": "s", "kind": "result", "seq": "2000"}
        with patch.object(report.metadata, "tokens", return_value=values), \
                patch.object(report.metadata, "update", side_effect=lambda pane, fields: values.update(fields)):
            report.finish("agy", "stop", {"transcriptPath": path}, "p")
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "later", "input_tokens": 5}) + "\n")
            report.finish("agy", "stop", {"transcriptPath": path}, "p")
            self.assertEqual(self.lookup("agy", values)["reply"], "declared")
            self.assertEqual(self.lookup("agy", values)["context_tokens"], 4)
            self.assertEqual(replies.latest_context({"agent": "agy"}, {}, values), 5)
            report.finish("agy", "stop", {"transcriptPath": path + ".other"}, "p")
            self.assertEqual(self.lookup("agy", values)["reply"], "declared")
            values.update(seq="3000", kind="question")
            self.assertIsNone(self.lookup("agy", values)["reply"])
            report.finish("agy", "stop", {"transcriptPath": path}, "p")
            self.assertEqual(self.lookup("agy", values)["reply"], "later")
