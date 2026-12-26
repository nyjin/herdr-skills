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
import declare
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

    def test_clock_correction_keeps_the_question_in_its_own_turn(self):
        old = 1700000010000
        for new in (old - 5000, old, old + 5000):
            with self.subTest(wall_time=new):
                tokens = {"hpw_ack": str(old)}
                with (patch.object(declare.metadata, "tokens", return_value=tokens),
                      patch.object(declare.metadata, "publish",
                                   side_effect=lambda pane, values, _, dest=tokens: dest.update(values))):
                    declare.publish_once("p", {"kind": "question", "seq": str(new)}, True)
                self.assertGreater(int(tokens["seq"]), old)
                earlier = {"type": "assistant", "timestamp": old + 100, "message": {"content": "old"}}
                start = {"type": "user", "timestamp": new - 100}
                self.store.claude_session(self.home, "shared", 1, [earlier, start])
                self.assertIsNone(self.lookup("claude", tokens)["reply"])
                answer = {"type": "assistant", "timestamp": new + 100, "message": {"content": "question"}}
                self.store.claude_session(self.home, "shared", 2, [earlier, start, answer])
                self.assertEqual(self.lookup("claude", tokens)["reply"], "question")

    def test_clock_correction_does_not_mix_agy_or_codex_turns(self):
        tokens = {"kind": "question", "seq": "10001", "declared": "5000"}
        path = self.store.write_jsonl("turns.jsonl", [
            {"type": "PLANNER_RESPONSE", "timestamp": 10200, "content": "old"},
            {"type": "USER_INPUT", "timestamp": 4600},
            {"type": "PLANNER_RESPONSE", "timestamp": 5200, "content": "current"}])
        tokens.update(transcript=path, transcript_turn="10001", transcript_end=str(os.path.getsize(path)))
        self.assertEqual(self.lookup("agy", tokens)["reply"], "current")
        self.store.codex_rollout("s", self.home, 1, [
            {"timestamp": 10200, "payload": {"type": "task_complete", "last_agent_message": "old"}},
            {"timestamp": 4600, "payload": {"type": "task_started"}},
            {"timestamp": 5200, "payload": {"type": "task_complete", "last_agent_message": "current"}}])
        self.assertEqual(self.lookup("codex", tokens)["reply"], "current")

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

    def stop(self, path):
        """Bind a declaration via the real Stop handler with simulated pane metadata."""
        values = {"hpw_live": "s", "kind": "question", "seq": "2000"}
        with patch.object(report.metadata, "tokens", return_value=values), \
                patch.object(report.metadata, "update", side_effect=lambda pane, fields: values.update(fields)):
            report.finish("agy", "stop", {"transcriptPath": path}, "p")
        return values

    def test_agy_incomplete_last_record_does_not_reuse_an_untimed_reply_or_read_the_next_turn(self):
        path = self.store.write_jsonl("logs/partial.jsonl", [
            {"type": "PLANNER_RESPONSE", "content": "previous turn", "input_tokens": 99}])
        final = json.dumps({"type": "PLANNER_RESPONSE", "content": "결정", "input_tokens": 3},
                           ensure_ascii=False).encode()   # split within the multibyte Korean reply
        split = final.index("결".encode()) + 1
        with open(path, "ab") as log:
            log.write(final[:split])
        values = self.stop(path)
        self.assertIsNone(self.lookup("agy", values)["reply"])
        with open(path, "ab") as log:
            log.write(final[split:] + b"\n")
            log.write(b'{"type":"PLANNER_RESPONSE","content":"next turn","input_tokens":7}\n')
        out = self.lookup("agy", values)
        self.assertEqual((out["reply"], out["context_tokens"]), ("결정", 3))

    def test_agy_retry_on_empty_or_unavailable_transcript_does_not_reach_another_turn(self):
        for state in ("empty", "missing"):
            with self.subTest(state=state):
                path = os.path.join(self.home, state)
                if state == "empty":
                    with open(path, "wb"):
                        pass
                values = self.stop(path)
                self.assertIsNone(self.lookup("agy", values)["reply"])
                self.store.write_jsonl(state, [
                    {"type": "PLANNER_RESPONSE", "content": "late question", "timestamp": 3000},
                    {"type": "PLANNER_RESPONSE", "content": "later turn", "timestamp": 4000}])
                self.assertEqual(self.lookup("agy", values)["reply"], "late question")

    def test_agy_stat_failure_still_keeps_the_first_stop_boundary(self):
        path = self.store.write_jsonl("logs/stat.jsonl", [
            {"type": "PLANNER_RESPONSE", "content": "past"},
            {"type": "PLANNER_RESPONSE", "content": "declared", "timestamp": 3000}])
        with patch.object(report.os.path, "getsize", side_effect=OSError("transient")):
            values = self.stop(path)
        with open(path, "a", encoding="utf-8") as log:
            log.write(json.dumps({"type": "PLANNER_RESPONSE", "content": "later"}) + "\n")
        self.assertEqual(self.lookup("agy", values)["reply"], "declared")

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
