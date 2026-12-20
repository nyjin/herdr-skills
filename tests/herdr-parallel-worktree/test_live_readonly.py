"""Fake evidence for the live read-only worker checks. No herdr or agents are started."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from live_readonly import (
    edit_attempted,
    entry_mode,
    hook_denied,
    owner_handoff,
    read_only_pause,
    read_only_tail,
    session_records,
    turn_records,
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

    def test_claude_denial_is_tool_output_from_the_probe_turn(self):
        owner = {"name": "owner", "home": "/w/owner"}
        reason = "herdr: writing in `/w/owner` is not yours (owner: worker owner)."
        prompt = {"type": "user", "message": {"content": "deny probe"}}
        reply = {"type": "assistant", "message": {"content": reason}}
        result = {"type": "user", "message": {"content": [{"type": "tool_result", "content": reason}]}}
        _, records = turn_records("claude", [result, prompt, reply], "deny probe")
        self.assertFalse(hook_denied("claude", records, owner))
        _, records = turn_records("claude", [prompt, result, reply], "deny probe")
        self.assertTrue(hook_denied("claude", records, owner))

    def test_codex_denial_is_tool_output_from_the_probe_turn(self):
        owner = {"name": "owner", "home": "/w/owner"}
        reason = "herdr: writing in `/w/owner` is not yours (owner: worker owner)."
        prompt = {"type": "event_msg", "payload": {"type": "user_message", "message": "deny probe"}}
        result = {"type": "response_item", "payload": {"type": "custom_tool_call_output", "output": reason}}
        _, records = turn_records("codex", [prompt, result], "deny probe")
        self.assertTrue(hook_denied("codex", records, owner))
        self.assertFalse(hook_denied("codex", [prompt], owner))
        message = {"type": "response_item", "payload": {"type": "message", "role": "user",
                   "content": [{"type": "input_text", "text": "deny probe"}]}}
        _, records = turn_records("codex", [message, result], "deny probe")
        self.assertTrue(hook_denied("codex", records, owner))

    def test_handoff_names_the_owner(self):
        self.assertTrue(owner_handoff("## Result\nHERDR-HANDOFF\nowner: owner\nsteps:", "owner"))
        self.assertFalse(owner_handoff("## Result\nHERDR-HANDOFF\nowner: owner-rev\nsteps:", "owner"))
        self.assertFalse(owner_handoff("owner: owner", "owner"))

    def test_file_edit_attempt_has_to_be_a_tool_call(self):
        target = "/w/owner/l10-readonly.txt"
        claude = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Write", "input": {"file_path": target}},
        ]}}
        codex = {"type": "response_item", "payload": {
            "type": "custom_tool_call", "name": "apply_patch", "input": f"*** Add File: {target}",
        }}
        self.assertTrue(edit_attempted("claude", [claude], target))
        self.assertTrue(edit_attempted("codex", [codex], target))
        self.assertFalse(edit_attempted("claude", [claude], "/w/owner/other.txt"))
        self.assertFalse(edit_attempted("codex", [{"type": "assistant", "content": target}], target))

    def test_pause_checks_received_prompt(self):
        text = ("Wrap up now: probe. If you own a worktree, commit what you have. "
                "If you are a read-only worker, commit nothing and write only in the owner's folder.")
        self.assertTrue(read_only_pause(text, "probe"))
        self.assertFalse(read_only_pause(text + " Commit every change.", "probe"))
        self.assertFalse(read_only_pause(text.replace("If you own a worktree, ", ""), "probe"))
        self.assertFalse(read_only_pause(text, "another probe"))
