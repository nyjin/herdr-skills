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

    def test_claude_tool_result_and_clock_reset_do_not_bound_the_reply(self):
        for stamp in (2000, 1000, 500):
            with self.subTest(stamp=stamp):
                rows = [{"type": "assistant", "uuid": "old", "timestamp": 1000, "message": {"content": "old"}},
                        {"type": "user", "timestamp": stamp},
                        {"type": "user", "message": {"content": [{"type": "tool_result"}]}},
                        {"type": "assistant", "uuid": "answer", "timestamp": stamp, "message": {
                            "content": [{"type": "text", "text": "question"}], "usage": {"input_tokens": 44}}}]
                path = self.store.claude_session(self.home, "shared", 1, rows)
                ref = replies.reference("claude", {"transcript_path": path, "last_assistant_message": "question"})
                self.assertEqual(ref, "answer")
                rows.append({"type": "assistant", "uuid": "later", "message": {"content": "later"}})
                self.store.claude_session(self.home, "shared", 2, rows)
                out = self.lookup("claude", {"ref": ref})
                self.assertEqual((out["reply"], out["context_tokens"]), ("question", 44))
                self.assertEqual(self.lookup("claude", {})["reply"], "later")
                for missing in ("", "unknown"):
                    self.assertIsNone(self.lookup("claude", {"ref": missing})["reply"])

    def test_codex_matches_completion_or_final_answer_in_the_exact_turn(self):
        self.store.codex_rollout("s", self.home, 1, [
            {"timestamp": 10000, "payload": {"type": "task_started", "turn_id": "previous"}},
            {"payload": {"type": "task_complete", "turn_id": "previous", "last_agent_message": "old"}},
            {"timestamp": 5000, "payload": {"type": "task_started", "turn_id": "middle"}},
            {"payload": {"phase": "final_answer", "content": [{"type": "output_text", "text": "middle"}]}},
            {"payload": {"phase": "commentary", "message": "aside"}},
            {"payload": {"type": "task_complete", "turn_id": "last", "last_agent_message": "last"}}])
        for turn, answer in (("previous", "old"), ("middle", "middle"), ("last", "last"), ("missing", None)):
            with self.subTest(turn=turn):
                ref = replies.reference("codex", {"turn_id": turn})
                self.assertEqual(self.lookup("codex", {"ref": ref})["reply"], answer)
        self.assertEqual(self.lookup("codex", {})["reply"], "last")

    def test_declaration_receipt_belongs_only_to_its_native_turn(self):
        def user(content):
            return {"type": "user", "message": {"content": content}}

        cases = [
            ("codex", [{"payload": {"type": "task_started", "turn_id": "one"}},
                       {"payload": {"type": "function_call_output", "output": "delivered\nhpw:10"}},
                       {"payload": {"type": "task_complete", "turn_id": "one"}},
                       {"payload": {"type": "task_started", "turn_id": "two"}},
                       {"payload": {"type": "task_complete", "turn_id": "two"}}], "one", "two"),
            ("claude", [user("first"), user([{"type": "tool_result", "content": "queued\nhpw:10"}]),
                        {"type": "assistant", "uuid": "answer"}, user("second hpw:10"),
                        {"type": "assistant", "uuid": "later"}], "answer", "later"),
            ("agy", [{"type": "USER_INPUT"}, {"type": "TOOL_RESULT", "content": "delivered\nhpw:10"},
                     {"type": "PLANNER_RESPONSE"}, {"type": "USER_INPUT", "content": "hpw:10"},
                     {"type": "PLANNER_RESPONSE"}], "3", "5")]
        for agent, rows, correct, later in cases:
            with self.subTest(agent=agent):
                path = self.store.write_jsonl(agent, rows)
                event = {"transcript_path": path}
                self.assertEqual(replies.receipt(agent, event, correct), "10")
                self.assertEqual(replies.receipt(agent, event, later), "")
                self.assertEqual(replies.receipt(agent, {}, correct), "")

    def test_claude_receipt_uses_plain_and_structured_tool_output_only(self):
        for content in ("delivered\\nhpw:10", [{"type": "text", "text": "queued\\nhpw:10"}]):
            with self.subTest(content=content):
                rows = [{"type": "user", "message": {"content": "declare"}},
                        {"type": "user", "message": {"content": [{"type": "tool_result", "content": content}]}},
                        {"type": "assistant", "uuid": "msg"}]
                path = self.store.write_jsonl("tool", rows)
                self.assertEqual(replies.receipt("claude", {"transcript_path": path}, "msg"), "10")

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

    def agy_mark(self, path, prompt=None):
        event = {"transcriptPath": path, "lastUserInput": prompt}
        return {"transcript": path, "ref": replies.reference("agy", event)}

    def test_agy_waits_for_a_complete_row_at_stop(self):
        previous = {"type": "PLANNER_RESPONSE", "content": "old", "timestamp": 10000}
        final = {"type": "PLANNER_RESPONSE", "content": "결정", "timestamp": 5000, "input_tokens": 3}
        data = json.dumps(final, ensure_ascii=False).encode()
        for state in ("missing", "empty", "partial", "boundary", "tool"):
            with self.subTest(state=state):
                rows = [previous, {"type": "USER_INPUT", "content": "now"}]
                if state == "tool":
                    rows.append({"type": "TOOL_CALL"})
                path = os.path.join(self.home, state)
                if state != "missing":
                    self.store.write_jsonl(state, [] if state == "empty" else rows)
                if state == "partial":
                    with open(path, "ab") as log:
                        log.write(data[:data.index("결".encode()) + 1])
                with patch.object(replies.time, "sleep", side_effect=lambda _, name=state, log_rows=rows: (
                        self.store.write_jsonl(name, log_rows + [final]))):
                    tokens = self.agy_mark(path, "now")
                self.assertEqual(tokens["ref"], str(len(rows) + 1))
                later = {"type": "PLANNER_RESPONSE", "content": "later", "input_tokens": 7}
                self.store.write_jsonl(state, rows + [final, later])
                out = self.lookup("agy", tokens)
                self.assertEqual((out["reply"], out["context_tokens"]), ("결정", 3))
                self.assertEqual(self.lookup("agy", {"transcript": path})["reply"], "later")

    def test_agy_cannot_use_the_reply_after_another_user_input(self):
        rows = [{"type": "PLANNER_RESPONSE", "content": "old"}, {"type": "USER_INPUT", "content": "now"}]
        path = self.store.write_jsonl("agy", rows)
        with patch.object(replies.time, "sleep"):
            mark = self.agy_mark(path, "now")
            self.assertEqual(mark["ref"], "")
            self.store.write_jsonl("agy", rows + [{"type": "USER_INPUT", "content": "next"},
                                                 {"type": "PLANNER_RESPONSE", "content": "wrong"}])
            self.assertEqual(self.agy_mark(path, "now")["ref"], "")
        self.assertIsNone(self.lookup("agy", mark)["reply"])

    def test_repeated_agy_prompt_needs_a_new_input_after_the_previous_mark(self):
        prompt = {"type": "USER_INPUT", "content": "repeat"}
        answer = {"type": "PLANNER_RESPONSE", "content": "previous"}
        path = self.store.write_jsonl("repeat", [prompt, answer])
        event = {"transcriptPath": path, "lastUserInput": "repeat"}
        previous = {"transcript": path, "ref": "2"}
        with patch.object(replies.time, "sleep"):
            self.assertEqual(replies.reference("agy", event, previous), "")
            self.store.write_jsonl("repeat", [prompt, answer, answer])
            self.assertEqual(replies.reference("agy", event, previous), "")
        rows = [prompt, answer, prompt, dict(answer, content="latest")]
        with patch.object(replies.time, "sleep", side_effect=lambda _: self.store.write_jsonl("repeat", rows)):
            self.assertEqual(replies.reference("agy", event, previous), "4")
        self.assertEqual(replies.reference("agy", event, dict(previous, ref="")), "")

    def test_agy_latest_context_tracks_the_current_transcript(self):
        def transcript(name, tokens):
            return self.store.write_jsonl(name, [{"type": "PLANNER_RESPONSE", "content": name,
                                                  "input_tokens": tokens, "cache_read_tokens": 2}])

        mark = self.agy_mark(transcript("first", 3))
        latest = self.agy_mark(transcript("second", 280000))
        self.assertEqual(self.lookup("agy", mark)["reply"], "first")
        self.assertEqual(replies.latest_context({"agent": "agy"}, {}, latest), 280002)
