"""hooks.py registers the guarded entry hooks with their event-specific arguments."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fake_herdr
from skill_paths import SKILL_DIR

# isort: split
from hpw.hooks import manage
from hpw.start import agents

GUARD = '[ "$HERDR_ENV" = 1 ] || exit 0; '


class RegistrationTest(unittest.TestCase):
    def setUp(self):
        self.hooks = manage.hook_entries("/SKILL")

    def test_registered_command_never_blocks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "scripts/hook.py"
            shutil.copytree(Path(SKILL_DIR) / "scripts/hpw", script.parent / "hpw")
            source = (Path(SKILL_DIR) / "scripts/hook.py").read_text()
            fake = fake_herdr.install(tmp)
            env = dict(os.environ, HERDR_ENV="1", HERDR_SKILLS_DATA_HOME=tmp, FAKE_HERDR_DIR=tmp,
                       PATH=fake + os.pathsep + os.environ["PATH"], TMPDIR=tmp)
            with patch.object(agents.paths, "SCRIPTS", str(script.parent)):
                inline = json.loads(agents.claude_settings())["hooks"]
            for agent, groups in (("claude", manage.hook_entries(tmp)), ("claude", inline),
                                  ("codex", manage.registration.agent_hook_entries("codex", tmp)),
                                  ("agy", manage.registration.agent_hook_entries("agy", tmp))):
                env.update(HERDR_PW_AGENT=agent, HERDR_PW_WORKER="" if groups is not inline and agent == "claude" else "w")
                for event, entries in groups.items():
                    entry, = entries
                    hook, = entry.get("hooks", [entry])
                    command = hook["command"]
                    for broken, overrides in (("no python", {}), ("unwritable cache", {"UV_CACHE_DIR": "/dev/null/uv"}),
                                              ("no uv", {"PATH": tmp}), ("missing script", {})):
                        with self.subTest(agent=agent, event=event, broken=broken):
                            script.write_text(source.replace(">=3.15", ">=3.99") if broken == "no python" else source)
                            if broken == "missing script":
                                script.unlink()
                            result = subprocess.run(command, shell=True, check=False, env=dict(env, **overrides), input="{}",
                                                    text=True, capture_output=True)
                            self.assertEqual((result.returncode, result.stdout), (1, ""), result.stderr)

    def test_working_hook_matches_direct_call(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HERDR_ENV="1", HERDR_PW_WORKER="", HERDR_SKILLS_DATA_HOME=tmp,
                       PATH=fake_herdr.install(tmp) + os.pathsep + os.environ["PATH"], FAKE_HERDR_DIR=tmp, TMPDIR=tmp)
            payload = json.dumps({"tool_name": "Bash", "cwd": tmp, "tool_input": {"command": "git worktree add ../x -b x"}})
            command = manage.hook_entries(SKILL_DIR)["PreToolUse"][0]["hooks"][0]["command"]
            direct = ["uv", "run", "--quiet", "--script", Path(SKILL_DIR) / "scripts/hook.py",
                      "--agent", "claude", "pre-tool-use"]
            expected = subprocess.run(direct, env=env, input=payload, capture_output=True, text=True, check=True)
            actual = subprocess.run(command, shell=True, env=env, input=payload, capture_output=True, text=True, check=True)
            self.assertTrue(expected.stdout)
            self.assertEqual(actual.stdout, expected.stdout)

    def test_one_command_per_event(self):
        self.assertEqual(set(self.hooks), {"PreToolUse", "Stop"})
        for event, arg in (("PreToolUse", "pre-tool-use"), ("Stop", "stop")):
            group, = self.hooks[event]
            hook, = group["hooks"]
            self.assertTrue(hook["command"].startswith(GUARD))
            self.assertTrue(hook["command"].endswith(f'/hook.py" --agent claude {arg} || exit 1'))
        self.assertNotIn("if", self.hooks["PreToolUse"][0]["hooks"][0])
        self.assertEqual(self.hooks["PreToolUse"][0]["matcher"],
                         "Bash|EnterWorktree|Agent|Task|Write|Edit|MultiEdit|NotebookEdit")
        self.assertIn('[ -z "$HERDR_PW_WORKER" ]', self.hooks["Stop"][0]["hooks"][0]["command"])
        self.assertEqual(self.hooks["Stop"][0]["hooks"][0]["timeout"], 5)

    def test_manage_marker_still_finds_every_group(self):
        # strip_ours() finds our groups by their skill path, so use a
        # skill directory shaped like a real install.
        entries = manage.hook_entries("/home/u/.claude/skills/herdr-parallel-worktree")
        group_count = sum(map(len, entries.values()))
        settings = {"hooks": json.loads(json.dumps(entries))}
        self.assertEqual(manage.strip_ours(settings), group_count)
        self.assertNotIn("hooks", settings)


if __name__ == "__main__":
    unittest.main()
