"""manage.py registers the guarded route and prompt hooks with their event-specific arguments."""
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

    ARGS = {   # (event, matcher) -> route.py argument
        ("PreToolUse", "Bash"): "pre-tool-use",
        ("PreToolUse", "EnterWorktree|Agent|Task"): "pre-tool-use",
        ("PreToolUse", "Write|Edit|MultiEdit|NotebookEdit"): "pre-tool-use-write",
        ("SessionStart", None): "session-start",
    }

    def test_every_command_is_guarded_and_names_its_argument(self):
        for event in self.hooks.keys() - {"UserPromptSubmit"}:
            for g in self.hooks[event]:
                with self.subTest(event=event, matcher=g.get("matcher")):
                    self.assertEqual(len(g["hooks"]), 1)
                    arg = self.ARGS[(event, g.get("matcher"))]
                    self.assertEqual(g["hooks"][0]["command"],
                                     GUARD + 'python3 -S "/SKILL/scripts/hooks/route.py" ' + arg)

    def test_expected_matchers(self):
        pre = [(g["matcher"], g["hooks"][0].get("if")) for g in self.hooks["PreToolUse"]]
        self.assertEqual(pre, [
            ("Bash", "Bash(*worktree add*)"),
            ("EnterWorktree|Agent|Task", None),
            ("Write|Edit|MultiEdit|NotebookEdit", None),
        ])
        self.assertNotIn("PostToolUse", self.hooks)
        self.assertNotIn("PostToolUseFailure", self.hooks)
        self.assertEqual(self.hooks["UserPromptSubmit"], [{"hooks": [{
            "type": "command", "timeout": 1,
            "command": GUARD + '[ -z "$HERDR_PW_WORKER" ] || exit 0; '
            'python3 -S "/SKILL/scripts/hooks/prompt.py" claude'}]}])
        # no matcher: every start (startup, resume, clear, compact) restates the role
        self.assertEqual(len(self.hooks["SessionStart"]), 1)
        self.assertIsNone(self.hooks["SessionStart"][0].get("matcher"))

    def test_route_accepts_exactly_the_registered_arguments(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("route_args", os.path.join(SKILL_DIR, "scripts", "hooks",
                                                                                 "route.py"))
        route = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(route)
        self.assertEqual(set(route.ALL_ARGS), set(self.ARGS.values()))
        self.assertEqual(set(route.NON_MAIN_ARGS), {"pre-tool-use-write"})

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
