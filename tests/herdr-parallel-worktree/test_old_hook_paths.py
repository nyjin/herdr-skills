"""Registrations survive a skill update until the user runs hooks.py on."""
import ast
import json
import os
import shlex
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import test_agent_registration as agents
from hpw.state import registration
from skill_paths import SCRIPT, SKILL_DIR

SCRIPTS = Path(SKILL_DIR) / "scripts"


class OldPathsTest(unittest.TestCase):
    def test_stubs_use_python_3_0_syntax(self):
        for script in (SCRIPTS / "hooks").glob("*.py"):
            with self.subTest(script=script.name):
                tree = ast.parse(script.read_text(), filename=str(script), feature_version=(3, 0))
                self.assertFalse(any(isinstance(node, ast.JoinedStr) for node in ast.walk(tree)))

    def test_old_registration_lets_the_call_through(self):
        events = ("pre-tool-use", "pre-tool-use-write", "post-tool-use", "session-start", "stop", "stop-failure", "ask")
        for script in ("entry.py", "route.py", "report.py"):
            for agent in ("claude", "codex", "agy", None):
                for event in events:
                    with self.subTest(script=script, agent=agent, event=event):
                        args = ["python3", "-S", str(SCRIPTS / "hooks" / script)]
                        if agent:
                            args.extend(["--agent", agent])
                        env = {"PATH": os.environ["PATH"], "HERDR_ENV": "1"}
                        if agent is None and event == "session-start":
                            env["PYTHONSAFEPATH"] = "1"
                        result = subprocess.run(["sh", "-c", shlex.join([*args, event])], text=True,
                                                input='{"tool_name":"AskUserQuestion"}', capture_output=True, check=False,
                                                env=env)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        if agent in (None, "claude") and event in ("session-start", "stop"):
                            message = json.loads(result.stdout)
                            self.assertEqual(set(message), {"systemMessage"})
                            self.assertEqual(message["systemMessage"], (
                                f'To keep the hooks, use uv run --quiet --script "{SCRIPTS}/hooks.py" on --skill-dir "{SKILL_DIR}". '
                                f'To turn them off and unregister all of them, use uv run --quiet --script "{SCRIPTS}/hooks.py" '
                                f'remove --skill-dir "{SKILL_DIR}".'))
                        else:
                            self.assertEqual(result.stdout, "")


class MigrationTest(agents.AgentSettings):
    def manage(self, action):
        result = subprocess.run([*SCRIPT, SCRIPTS / "hooks.py", action, "--skill-dir", SKILL_DIR],
                                env=self.env, capture_output=True, check=True)
        return json.loads(result.stdout)

    def old_entry(self, agent, event):
        cmd = registration.command(SKILL_DIR, agent, event)
        cmd["command"] = cmd["command"].replace("/scripts/hook.py", "/scripts/hooks/entry.py").removesuffix(" || exit 1")
        return cmd

    def seed(self, agent, path):
        def old(script, event):
            args = "" if agent == "claude" and script == "route" else f"--agent {agent} "
            return {"type": "command", "command": f'python3 -S "{SCRIPTS}/hooks/{script}.py" {args}{event}'}

        # v5.1.0 split routing and reporting. v6.1.1 dispatched both through entry.
        hooks = {"SessionStart": [old("route" if agent != "agy" else "report", "session-start")],
                 "PreToolUse": [old("route", "pre-tool-use")]}
        if agent == "claude":
            hooks["PostToolUse"] = [old("route", "post-tool-use")]
            hooks["PreToolUse"].append(old("route", "pre-tool-use-write"))
        else:
            hooks["Stop"] = [old("report", "stop")]
            if agent == "codex":
                hooks["SessionStart"].append(old("report", "session-start"))
        for event, arg in (("SessionStart", "session-start"), ("Stop", "stop"), ("PreToolUse", "pre-tool-use")):
            if agent != "claude" or event != "SessionStart":
                hooks.setdefault(event, []).append(old("entry", arg))
        if agent == "agy":
            hooks["PreToolUse"] = [{"matcher": "*", "hooks": hooks["PreToolUse"]}]
            data = {registration.GROUP: hooks, "other": {"Stop": [self.foreign]}}
        else:
            data = {"hooks": {key: [{"hooks": items}] for key, items in hooks.items()}}
            data["hooks"]["Stop"][0]["hooks"].append(self.foreign)
        Path(path).parent.mkdir(exist_ok=True)
        Path(path).write_text(json.dumps(data))

    foreign = {"type": "command", "command": "other"}

    def test_on_keeps_a_longer_script_name_when_replacing_our_hooks(self):
        current = registration.command(SKILL_DIR, "claude", "stop")
        local = dict(current, command=current["command"].replace("/hook.py", "/hook.py.local"))
        group = {"hooks": [local, current, self.old_entry("claude", "stop")]}
        Path(self.claude).write_text(json.dumps({"hooks": {"Stop": [group]}}))
        self.manage("on")
        expected = registration.hook_entries(SKILL_DIR)
        expected["Stop"].insert(0, {"hooks": [local]})
        self.assertEqual(json.loads(Path(self.claude).read_text())["hooks"], expected)

    def test_on_keeps_skill_with_a_longer_directory_name(self):
        for script in ("hook.py", "hooks/entry.py"):
            with self.subTest(script=script):
                other = f'python3 "/opt/other-herdr-parallel-worktree/scripts/{script}" stop'
                group = {"hooks": [{"type": "command", "command": other}]}
                Path(self.claude).write_text(json.dumps({"hooks": {"Stop": [group]}}))
                self.manage("on")
                self.assertIn(group, json.loads(Path(self.claude).read_text())["hooks"]["Stop"])

    def test_status_counts_only_the_current_claude_hooks(self):
        entries = registration.hook_entries(SKILL_DIR)
        for key, event in (("PreToolUse", "pre-tool-use"), ("Stop", "stop")):
            entries[key][0]["hooks"][0].update(self.old_entry("claude", event))
        Path(self.claude).write_text(json.dumps({"hooks": entries}))
        for action, expected in (("status", False), ("on", True)):
            status = self.manage(action)
            self.assertEqual((status["registered_in_settings"], status["prompt_hooks"]["claude"]), (expected, expected))

    def test_on_replaces_every_older_registration(self):
        self.install("codex", "agy")
        files = {"claude": self.claude, "codex": self.codex, "agy": self.agy}
        for agent, path in files.items():
            self.seed(agent, path)
        self.manage("on")
        for agent, path in files.items():
            raw = Path(path).read_text()
            self.assertNotIn("/scripts/hooks/", raw)
            data = json.loads(raw)
            if agent == "agy":
                self.assertEqual(data.pop("other"), {"Stop": [self.foreign]})
                self.assertEqual(data, {registration.GROUP: registration.agent_hook_entries(agent, SKILL_DIR)})
            else:
                self.assertEqual(data["hooks"]["Stop"].pop(0), {"hooks": [self.foreign]})
                expected = (registration.hook_entries(SKILL_DIR) if agent == "claude"
                            else registration.agent_hook_entries(agent, SKILL_DIR))
                self.assertEqual(data, {"hooks": expected})

    def test_old_command_is_not_registered(self):
        events = {}
        for key, action in (("SessionStart", "session-start"), ("Stop", "stop")):
            events[key] = [{"hooks": [self.old_entry("codex", action)]}]
        Path(self.codex).parent.mkdir()
        Path(self.codex).write_text(json.dumps({"hooks": events}))
        with patch.dict(os.environ, self.env):
            self.assertFalse(registration.agent_registered("codex", SKILL_DIR))
