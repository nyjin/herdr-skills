"""Fake evidence for the live read-only worker checks. No herdr or agents are started."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from live_readonly import (
    entry_mode,
    read_only_tail,
    received_prompt,
    session_records,
)
from test_finalize import NO_BRANCH_TAIL, READ_ONLY_TAIL, TAIL


class ReadOnlyEvidenceTest(unittest.TestCase):
    def test_closing_paragraph(self):
        brief = "# [owner-rev] Review\n\n## Goal\nRead the worktree.\n\n"
        self.assertTrue(read_only_tail(brief + READ_ONLY_TAIL + "\n"))
        self.assertFalse(read_only_tail(brief + TAIL))
        self.assertFalse(read_only_tail(brief + NO_BRANCH_TAIL))
        self.assertFalse(read_only_tail(brief + READ_ONLY_TAIL + "\n\nMore work"))

    def test_registry_mode(self):
        entries = {"owner": {"mode": "worktree"}, "owner-rev": {"mode": "tab-of"}}
        self.assertEqual(entry_mode(entries, "owner-rev"), "tab-of")
        self.assertEqual(entry_mode(entries, "owner"), "worktree")
        self.assertIsNone(entry_mode(entries, "missing"))
        self.assertIsNone(entry_mode({"owner-rev": None}, "owner-rev"))
        self.assertIsNone(entry_mode([], "owner-rev"))

    def test_session_records_use_report_session_in_shared_worktree(self):
        worker = {"agent": "claude", "home": "/w/owner"}
        entries = [{"id": "owner", "path": "owner.jsonl"}, {"id": "reviewer", "path": "reviewer.jsonl"}]
        records = [{"type": "user", "message": {"content": "received probe"}}]
        read = Mock(return_value=iter(records))
        store = SimpleNamespace(SESSIONS={"claude": lambda _: iter(entries)}, records=read)
        with patch("live_readonly.importlib.import_module", return_value=store):
            self.assertEqual(session_records(worker, {"session": "reviewer"}), records)
            read.assert_called_once_with("reviewer.jsonl")
            self.assertEqual(session_records(worker, {"session": "missing"}), [])

    def test_claude_received_prompt_excludes_tool_results_and_replies(self):
        prompt = {"type": "user", "message": {"content": "received probe"}}
        reply = {"type": "assistant", "message": {"content": "received probe"}}
        result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": "received probe"}]}}
        self.assertEqual(received_prompt("claude", [prompt, result, reply], "received probe"), "received probe")
        self.assertEqual(received_prompt("claude", [result, reply], "received probe"), "")

    def test_codex_received_prompt_from_both_record_formats(self):
        prompt = {"type": "event_msg", "payload": {"type": "user_message", "message": "received probe"}}
        result = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": "received probe"}}
        message = {"type": "response_item", "payload": {"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": "received probe"}]}}
        self.assertEqual(received_prompt("codex", [prompt, result], "received probe"), "received probe")
        self.assertEqual(received_prompt("codex", [message, result], "received probe"), "received probe")
        self.assertEqual(received_prompt("codex", [result], "received probe"), "")
