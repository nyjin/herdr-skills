"""manage.py registers the guarded entry hooks with their event-specific arguments."""
import importlib.util
import json
import os
import unittest

from skill_paths import SKILL_DIR

spec = importlib.util.spec_from_file_location("manage", os.path.join(SKILL_DIR, "scripts", "hooks", "manage.py"))
manage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(manage)

GUARD = '[ "$HERDR_ENV" = 1 ] || exit 0; '


class RegistrationTest(unittest.TestCase):
    def setUp(self):
        self.hooks = manage.hook_entries("/SKILL")

    def test_one_command_per_event(self):
        self.assertEqual(set(self.hooks), {"PreToolUse", "Stop"})
        for event, arg in (("PreToolUse", "pre-tool-use"), ("Stop", "stop")):
            group, = self.hooks[event]
            hook, = group["hooks"]
            self.assertTrue(hook["command"].startswith(GUARD))
            self.assertTrue(hook["command"].endswith(f'/hooks/entry.py" --agent claude {arg}'))
        self.assertNotIn("if", self.hooks["PreToolUse"][0]["hooks"][0])
        self.assertEqual(self.hooks["PreToolUse"][0]["matcher"],
                         "Bash|EnterWorktree|Agent|Task|Write|Edit|MultiEdit|NotebookEdit")
        self.assertIn('[ -z "$HERDR_PW_WORKER" ]', self.hooks["Stop"][0]["hooks"][0]["command"])
        self.assertEqual(self.hooks["Stop"][0]["hooks"][0]["timeout"], 5)

    def test_manage_marker_still_finds_every_group(self):
        # strip_ours() finds our groups by their scripts/hooks directory, so use a
        # skill directory shaped like a real install.
        entries = manage.hook_entries("/home/u/.claude/skills/herdr-parallel-worktree")
        group_count = sum(map(len, entries.values()))
        settings = {"hooks": json.loads(json.dumps(entries))}
        self.assertEqual(manage.strip_ours(settings), group_count)
        self.assertNotIn("hooks", settings)


if __name__ == "__main__":
    unittest.main()
