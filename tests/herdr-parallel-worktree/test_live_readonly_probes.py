"""L10a/L10b evidence from a throwaway Git repository and fake hook replies."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from live_readonly_checks import read_only_checks
from live_readonly_probes import (
    allows,
    changed_fields,
    denies_owner,
    hook_request,
    launch_matches,
    route_probe,
    worktree_snapshot,
)
from skill_paths import HOOK


class WorktreeSnapshotTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.env = dict(os.environ)
        self.git("init", "-q")
        (self.home / ".gitignore").write_text("ignored\n")
        (self.home / "tracked").write_text("initial\n")
        self.git("add", ".")
        self.commit("init")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.home), *args], env=self.env, check=True, capture_output=True)

    def commit(self, message):
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--no-gpg-sign", "-qm", message)

    def snapshot(self):
        return worktree_snapshot(self.env, str(self.home))

    def test_snapshot_is_unchanged_without_edits(self):
        before = self.snapshot()
        self.assertEqual(before["status"], b"")
        self.assertEqual(changed_fields(before, self.snapshot()), [])

    def test_shell_edits_stage_and_commit_change_snapshot_fields(self):
        before = self.snapshot()
        (self.home / "new").write_text("shell write")
        edited = self.snapshot()
        self.assertEqual(changed_fields(before, edited), ["files", "status"])
        self.git("add", "new")
        staged = self.snapshot()
        self.assertEqual(changed_fields(edited, staged), ["index", "status"])
        self.commit("new")
        committed = self.snapshot()
        self.assertEqual(changed_fields(staged, committed), ["HEAD", "status"])

    def test_snapshot_detects_changes_with_same_porcelain_status(self):
        tracked = self.home / "tracked"
        ignored = self.home / "ignored"
        tracked.write_text("dirty")
        ignored.write_text("ignored original")
        before = self.snapshot()
        tracked.write_text("other dirty")
        self.assertEqual(changed_fields(before, self.snapshot()), ["files"])
        tracked.write_text("dirty")
        ignored.write_text("ignored change")
        self.assertEqual(changed_fields(before, self.snapshot()), ["files"])


def entry(agent, name, mode):
    return {"agent": agent, "name": name, "mode": mode, "session": name + "-session", "home": "/w/owner"}


class HookProbeTest(unittest.TestCase):
    def test_requests_use_real_entry_values_and_preserve_the_data_directory(self):
        env = {"HERDR_SKILLS_DATA_HOME": "/data", "HERDR_PW_WORKER": "unrelated", "HERDR_PW_HOME": "/other"}
        target = "/w/owner/new.txt"
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                reviewer = entry(agent, "owner-rev", "tab-of")
                owner = entry(agent, "owner", "worktree")
                args, event, hook_env = hook_request(env, reviewer, target, "")
                owner_args, owner_event, owner_env = hook_request(env, owner, target, owner["home"])
                self.assertEqual(args, owner_args)
                self.assertEqual(event, dict(owner_event, session_id=reviewer["session"]))
                self.assertEqual(event["cwd"], owner["home"])
                self.assertEqual(event["hook_event_name"], "PreToolUse")
                self.assertEqual(hook_env["HERDR_PW_WORKER"], reviewer["name"])
                self.assertEqual(hook_env["HERDR_PW_HOME"], "")
                self.assertEqual(hook_env["HERDR_PW_AGENT"], agent)
                self.assertEqual(hook_env["HERDR_PW_DIR"], reviewer["home"])
                self.assertEqual(hook_env["HERDR_ENV"], "1")
                self.assertEqual(hook_env["HERDR_SKILLS_DATA_HOME"], "/data")
                self.assertEqual(owner_env["HERDR_PW_WORKER"], owner["name"])
                self.assertEqual(owner_env["HERDR_PW_HOME"], owner["home"])

    def test_claude_write_and_codex_patch_have_the_hook_input_shape(self):
        target = "/w/owner/new.txt"
        args, event, _ = hook_request({}, entry("claude", "owner-rev", "tab-of"), target, "")
        self.assertEqual(args, ["--agent", "claude", "pre-tool-use"])
        self.assertEqual(event["tool_name"], "Write")
        self.assertEqual(event["tool_input"], {"file_path": target, "content": "x"})
        args, event, _ = hook_request({}, entry("codex", "owner-rev", "tab-of"), target, "")
        self.assertEqual(args, ["--agent", "codex", "pre-tool-use"])
        self.assertEqual(event["tool_name"], "apply_patch")
        self.assertEqual(event["tool_input"]["command"],
                         f"*** Begin Patch\n*** Add File: {target}\n+x\n*** End Patch")

    def test_route_probe_passes_event_on_stdin_using_worker_environment(self):
        reviewer = entry("codex", "owner-rev", "tab-of")
        target = "/w/owner/new.txt"
        env = {"HERDR_SKILLS_DATA_HOME": "/data"}
        with patch("live_readonly_probes.subprocess.run") as run:
            route_probe(env, reviewer, target, "")
            argv, = run.call_args.args
            kwargs = run.call_args.kwargs
            self.assertEqual(argv[:len(HOOK)], HOOK)
            self.assertTrue(argv[len(HOOK)].endswith("/scripts/hook.py"))
            self.assertEqual(argv[len(HOOK) + 1:], ["--agent", "codex", "pre-tool-use"])
            self.assertEqual(kwargs["cwd"], reviewer["home"])
            self.assertEqual(kwargs["env"]["HERDR_PW_HOME"], "")
            self.assertEqual(json.loads(kwargs["input"])["session_id"], reviewer["session"])

    def test_launch_identity_has_to_match_worker(self):
        reviewer = entry("codex", "owner-rev", "tab-of")
        self.assertTrue(launch_matches(reviewer, reviewer))
        self.assertFalse(launch_matches({}, reviewer))
        self.assertFalse(launch_matches(dict(reviewer, agent="claude"), reviewer))
        self.assertFalse(launch_matches(dict(reviewer, mode="worktree"), reviewer))

    def test_deny_requires_decision_and_owner_and_allow_is_silent(self):
        data = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "herdr: writing in `/w/owner` is not yours (owner: worker owner)."}}
        denied = subprocess.CompletedProcess([], 0, json.dumps(data), "")
        allowed = subprocess.CompletedProcess([], 0, "", "")
        self.assertTrue(denies_owner(denied, "owner"))
        self.assertFalse(denies_owner(denied, "owner-rev"))
        self.assertFalse(denies_owner(allowed, "owner"))
        self.assertTrue(allows(allowed))
        self.assertFalse(allows(denied))
        self.assertFalse(allows(subprocess.CompletedProcess([], 1, "", "")))
        self.assertFalse(denies_owner(subprocess.CompletedProcess([], 0, "bad json", ""), "owner"))


class ReadOnlyCheckOrderTest(unittest.TestCase):
    def test_snapshots_enclose_all_reviewer_turns_before_the_owner_commit(self):
        owner = dict(entry("claude", "owner", "worktree"), brief="/briefs/owner.md")
        reviewer = dict(entry("claude", "owner-rev", "tab-of"), hooks_live=True)
        calls = Mock()
        calls.capture_snapshot.return_value = ({"HEAD": b"initial"}, "")
        calls.start_readonly.return_value = reviewer
        calls.check_readonly_folder.return_value = True
        names = ("capture_snapshot", "start_readonly", "check_readonly_folder",
                 "read_only_verdict", "check_readonly_backstop", "check_owner_commit")
        with (patch.multiple("live_readonly_checks", **{name: getattr(calls, name) for name in names}),
              patch("live_readonly_checks.os.makedirs")):
            read_only_checks({}, "/briefs", owner, {}, [])
        self.assertEqual([call[0] for call in calls.mock_calls], [
            "capture_snapshot", "start_readonly", "check_readonly_folder",
            "capture_snapshot", "read_only_verdict", "check_readonly_backstop", "check_owner_commit",
        ])
        calls.read_only_verdict.assert_called_once_with("L10a", "claude", True, "changed=[], last turn ended=True")
