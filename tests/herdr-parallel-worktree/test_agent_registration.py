"""Registration and migration of worker hooks in isolated agent settings files."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from skill_paths import SKILL_DIR
from test_registration import GUARD, manage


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

    def test_invalid_report_event_raises_registration_error(self):
        from unittest.mock import patch

        registration = manage.registration
        with patch.dict(os.environ, self.env):
            self.assertFalse(registration.agent_registered("codex", self.SKILL))
            os.makedirs(os.path.dirname(self.codex))
            with open(self.codex, "w") as f:
                json.dump({"hooks": {"Stop": {}}}, f)
            with self.assertRaisesRegex(registration.RegistrationError, "hooks.Stop must be a list"):
                registration.agent_registered("codex", self.SKILL)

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
        return GUARD + (f'[ -n "$HERDR_PW_WORKER" ] || exit 0; python3 -S "{self.SKILL}/scripts/hooks/{script}" '
                f"--agent {agent} {arg}")

    def test_on_removes_stale_skill_hook_and_keeps_unrelated_hooks(self):
        ours = {"matcher": "Skill", "hooks": [{"type": "command",
                 "command": GUARD + f'python3 -S "{self.SKILL}/scripts/hooks/route.py" post-tool-use'}]}
        other = {"matcher": "Skill", "hooks": [{"type": "command", "command": "other"}]}
        # Upgrade both the original split matchers and manually merged groups.
        # A user command may share a matcher with a command that is being retired.
        mixed = {"matcher": "Skill", "hooks": ours["hooks"] + other["hooks"]}
        for groups in ([ours], [ours, other], [mixed]):
            with self.subTest(groups=groups):
                with open(self.claude, "w") as f:
                    old = {"PostToolUse": groups, "SessionStart": [ours], "UserPromptSubmit": [ours], "PreToolUse": [ours] * 3}
                    json.dump({"hooks": old}, f)
                self.manage("on")
                expected = manage.hook_entries(self.SKILL)
                if groups != [ours]:
                    expected["PostToolUse"] = [other]
                self.assertEqual(self.load(self.claude), {"hooks": expected})
                self.manage("on")
                self.assertEqual(self.load(self.claude), {"hooks": expected})

    def test_relative_report_paths_do_not_depend_on_the_checkers_directory(self):
        self.install("codex", "agy")
        self.SKILL = os.path.realpath(SKILL_DIR)
        self.manage("on")
        relative = os.path.relpath(self.SKILL)
        for path in (self.codex, self.agy):
            with open(path) as f:
                raw = f.read()
            with open(path, "w") as f:
                f.write(raw.replace(self.SKILL, relative))
        status = self.manage("status")
        self.assertFalse(status["codex"])
        self.assertFalse(status["agy"])

    def test_registered_through_a_skill_link(self):
        self.install("codex", "agy")
        self.SKILL = os.path.join(self.tmp, "linked skill")
        os.symlink(SKILL_DIR, self.SKILL)
        self.manage("on")
        self.SKILL = os.path.realpath(SKILL_DIR)
        status = self.manage("status")
        self.assertTrue(status["codex"])
        self.assertTrue(status["agy"])
        for path in (self.codex, self.agy):
            with open(path) as f:
                raw = f.read()
            with open(path, "w") as f:
                f.write(raw.replace("|| exit 0", "|| exit 1"))
        status = self.manage("status")
        self.assertFalse(status["codex"])
        self.assertFalse(status["agy"])

    def test_codex_entries(self):
        os.makedirs(os.path.dirname(self.codex))
        other_prompt = {"hooks": [{"type": "command", "command": "other-prompt"}]}
        # The old codex start had two commands: a role and a marker. Reinstalling must leave just the marker.
        stale_prompt = {"hooks": [{"type": "command",
                                   "command": f'python3 -S "{self.SKILL}/scripts/hooks/prompt.py" codex'}]}
        with open(self.codex, "w") as f:
            json.dump({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}],
                                 "SessionStart": [stale_prompt] * 2,
                                 "UserPromptSubmit": [stale_prompt, other_prompt]}, "x": 1}, f)
        self.install("codex")
        self.manage("on")
        data = self.load(self.codex)
        c = lambda *a: {"type": "command", "command": self.cmd(*a)}
        self.assertEqual(data, {"x": 1, "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "other"}]}, {"hooks": [c("entry.py", "codex", "stop")]}],
            "SessionStart": [{"hooks": [c("entry.py", "codex", "session-start")]}],
            "UserPromptSubmit": [other_prompt],
            "PreToolUse": [{"matcher": "Bash|apply_patch", "hooks": [c("entry.py", "codex", "pre-tool-use")]}]}})
        self.assertTrue(os.path.exists(self.codex + ".herdr-pw.bak"))
        self.assertEqual(self.load(self.codex + ".herdr-pw.bak")["x"], 1)

    def test_agy_group(self):
        os.makedirs(os.path.dirname(self.agy))
        other = {"orca-status": {"Stop": [{"type": "command", "command": "orca"}],
                                 "PreInvocation": [{"type": "command", "command": "other-prompt"}]}}
        before = dict(other, **{"herdr-parallel-worktree": {
            "PreInvocation": [{"type": "command", "command": f'python3 -S "{self.SKILL}/scripts/hooks/prompt.py" agy'}]}})
        with open(self.agy, "w") as f:
            json.dump(before, f)
        self.install("agy")
        self.manage("on")
        data = self.load(self.agy)
        c = lambda *a: {"type": "command", "command": self.cmd(*a)}
        self.assertEqual(data, dict(other, **{"herdr-parallel-worktree": {
            "SessionStart": [c("entry.py", "agy", "session-start")],
            "Stop": [c("entry.py", "agy", "stop")],
            "PreToolUse": [{"matcher": "*", "hooks": [c("entry.py", "agy", "pre-tool-use")]}]}}))
        # the backup is the file before the skill's first change, written once
        self.assertEqual(self.load(self.agy + ".herdr-pw.bak"), before)
        self.manage("remove")
        self.assertEqual(self.load(self.agy), other)
        self.assertEqual(self.load(self.agy + ".herdr-pw.bak"), before)

    def test_status_ignores_obsolete_prompt_only_registrations(self):
        os.makedirs(os.path.dirname(self.codex))
        os.makedirs(os.path.dirname(self.agy))
        stale = {"type": "command", "command": f'python3 -S "{self.SKILL}/scripts/hooks/prompt.py"'}
        with open(self.codex, "w") as f:
            json.dump({"hooks": {"UserPromptSubmit": [{"hooks": [stale]}]}}, f)
        with open(self.agy, "w") as f:
            json.dump({"herdr-parallel-worktree": {"PreInvocation": [stale]}}, f)
        out = self.manage("status")
        self.assertEqual((out["codex"], out["agy"]), (False, False))
        self.assertEqual(out["prompt_hooks"], {"claude": False})
        self.manage("remove")
        self.assertEqual(self.load(self.codex), {})
        self.assertEqual(self.load(self.agy), {})

    def test_on_twice_is_idempotent_and_off_preserves_reports(self):
        self.install("codex", "agy")
        self.manage("on")
        once = [self.load(p) for p in (self.codex, self.agy)]
        self.manage("on")
        off = self.manage("off")
        self.assertEqual([self.load(p) for p in (self.codex, self.agy)], once)
        self.assertEqual((off["mode"], off["codex"], off["agy"]), ("off", True, True))
        self.assertEqual(off["prompt_hooks"], {"claude": True})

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
        self.assertEqual(status["prompt_hooks"], {"claude": False})


if __name__ == "__main__":
    unittest.main()
