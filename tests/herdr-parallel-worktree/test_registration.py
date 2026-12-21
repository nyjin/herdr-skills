"""manage.py registers the guarded route and prompt hooks with their event-specific arguments."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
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
                for h in g["hooks"]:
                    with self.subTest(event=event, matcher=g.get("matcher"), cmd=h["command"]):
                        self.assertTrue(h["command"].startswith(GUARD + 'python3 -S "/SKILL/scripts/hooks/route.py" '))
                        self.assertTrue(h["command"].endswith(" " + self.ARGS[(event, g.get("matcher"))]))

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
        self.assertEqual([g.get("matcher") for g in self.hooks["SessionStart"]], [None])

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
        groups = [g for gs in entries.values() for g in gs]
        settings = {"hooks": json.loads(json.dumps(entries))}
        self.assertEqual(manage.strip_ours(settings), len(groups))
        self.assertNotIn("hooks", settings)


class AgentHooksTest(unittest.TestCase):
    """manage.py on registers codex's and agy's report hooks and guards in their user-level files."""

    SKILL = "/home/u/.claude/skills/herdr-parallel-worktree"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.codex = os.path.join(self.tmp, "codex", "hooks.json")
        self.agy = os.path.join(self.tmp, "gemini", "hooks.json")
        self.claude = os.path.join(self.tmp, "claude-settings.json")
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        self.env = dict(env, HERDR_SKILLS_DATA_HOME=os.path.join(self.tmp, "data"), HERDR_PW_CODEX_HOOKS=self.codex,
                        HERDR_PW_AGY_HOOKS=self.agy, HERDR_PW_CLAUDE_SETTINGS=self.claude,
                        PATH=os.path.join(self.tmp, "bin"))
        os.makedirs(self.env["PATH"])

    def install(self, *agents):
        for agent in agents:
            path = os.path.join(self.env["PATH"], agent)
            # Executable presence is enough; the command is never run.
            if not os.path.isdir(path):
                open(path, "a").close()
                os.chmod(path, 0o755)

    def manage(self, *args):
        r = subprocess.run([sys.executable, os.path.join(SKILL_DIR, "scripts", "hooks", "manage.py"), *args,
                            "--skill-dir", self.SKILL], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def load(self, path):
        with open(path) as f:
            return json.load(f)

    def cmd(self, script, agent, arg):
        return (f'[ -n "$HERDR_PW_WORKER" ] || exit 0; python3 -S "{self.SKILL}/scripts/hooks/{script}" '
                f"--agent {agent} {arg}")

    def test_on_removes_stale_skill_hook_and_keeps_unrelated_hooks(self):
        ours = {"matcher": "Skill", "hooks": [{"type": "command",
                 "command": GUARD + f'python3 -S "{self.SKILL}/scripts/hooks/route.py" post-tool-use'}]}
        other = {"matcher": "Skill", "hooks": [{"type": "command", "command": "other"}]}
        for groups in ([ours], [ours, other]):
            with self.subTest(groups=groups):
                with open(self.claude, "w") as f:
                    json.dump({"hooks": {"PostToolUse": groups}}, f)
                self.manage("on")
                expected = manage.hook_entries(self.SKILL)
                if other in groups:
                    expected["PostToolUse"] = [other]
                self.assertEqual(self.load(self.claude), {"hooks": expected})
                self.manage("on")
                self.assertEqual(self.load(self.claude), {"hooks": expected})

    def test_codex_entries(self):
        os.makedirs(os.path.dirname(self.codex))
        with open(self.codex, "w") as f:
            json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}, "x": 1}, f)
        self.install("codex")
        self.manage("on")
        data = self.load(self.codex)
        c = lambda *a: {"type": "command", "command": self.cmd(*a)}   # noqa: E731
        self.assertEqual(data, {"x": 1, "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "other"}]}, {"hooks": [c("report.py", "codex", "stop")]}],
            "SessionStart": [{"hooks": [c("route.py", "codex", "session-start")]},
                             {"hooks": [c("report.py", "codex", "session-start")]}],
            "UserPromptSubmit": [{"hooks": [manage.prompt_entry(self.SKILL, "codex")]}],
            "PreToolUse": [{"matcher": "Bash|apply_patch", "hooks": [c("route.py", "codex", "pre-tool-use")]}]}})
        self.assertTrue(os.path.exists(self.codex + ".herdr-pw.bak"))
        self.assertEqual(self.load(self.codex + ".herdr-pw.bak")["x"], 1)

    def test_agy_group(self):
        os.makedirs(os.path.dirname(self.agy))
        with open(self.agy, "w") as f:
            json.dump({"orca-status": {"Stop": [{"type": "command", "command": "orca"}]}}, f)
        self.install("agy")
        self.manage("on")
        data = self.load(self.agy)
        c = lambda *a: {"type": "command", "command": self.cmd(*a)}   # noqa: E731
        self.assertEqual(data, {"orca-status": {"Stop": [{"type": "command", "command": "orca"}]},
                                "herdr-parallel-worktree": {
                                    "SessionStart": [c("report.py", "agy", "session-start")],
                                    "Stop": [c("report.py", "agy", "stop")],
                                    "PreInvocation": [manage.prompt_entry(self.SKILL, "agy")],
                                    "PreToolUse": [{"matcher": "*", "hooks": [c("route.py", "agy", "pre-tool-use")]}]}})
        # the backup is the file before the skill's first change, written once
        with open(self.agy + ".herdr-pw.bak") as f:
            self.assertNotIn("herdr-parallel-worktree", f.read())
        self.manage("remove")
        self.assertEqual(self.load(self.agy), {"orca-status": {"Stop": [{"type": "command", "command": "orca"}]}})
        with open(self.agy + ".herdr-pw.bak") as f:
            self.assertNotIn("herdr-parallel-worktree", f.read())

    def test_on_twice_is_idempotent_and_off_preserves_reports(self):
        self.install("codex", "agy")
        self.manage("on")
        once = [self.load(p) for p in (self.codex, self.agy)]
        self.manage("on")
        off = self.manage("off")
        self.assertEqual([self.load(p) for p in (self.codex, self.agy)], once)
        self.assertEqual((off["mode"], off["codex"], off["agy"]), ("off", True, True))
        self.assertEqual(off["prompt_hooks"], dict.fromkeys(("claude", "codex", "agy"), True))

    def test_on_skips_uninstalled_agents(self):
        status = self.manage("on")
        self.assertEqual((status["codex"], status["agy"]), (False, False))
        self.assertFalse(os.path.exists(self.codex))
        self.assertFalse(os.path.exists(self.agy))
        self.install("codex")
        status = self.manage("on")
        self.assertEqual((status["codex"], status["agy"]), (True, False))
        self.assertFalse(os.path.exists(self.agy))
        self.install("agy")
        os.remove(os.path.join(self.env["PATH"], "codex"))
        self.manage("remove")
        status = self.manage("on")
        self.assertEqual((status["codex"], status["agy"]), (False, True))

    def test_remove_clears_both(self):
        self.install("codex")
        self.manage("on")
        self.install("agy")
        self.manage("on")
        self.manage("remove")
        self.assertEqual(self.load(self.codex), {})
        self.assertEqual(self.load(self.agy), {})
        status = self.manage("status")
        self.assertEqual((status["codex"], status["agy"]), (False, False))
        self.assertEqual(status["prompt_hooks"], dict.fromkeys(("claude", "codex", "agy"), False))


if __name__ == "__main__":
    unittest.main()
