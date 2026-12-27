"""Prompt reminders read only the caller's unread worker reports."""
import json
import os
import subprocess
import sys
import tempfile
import unittest

import fake_herdr
from skill_paths import SKILL_DIR

PROMPT = os.path.join(SKILL_DIR, "scripts", "hooks", "entry.py")


class PromptTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = os.path.join(tmp.name, "herdr-parallel-worktree")
        os.makedirs(self.data)
        self.path = os.path.join(tmp.name, "state.json")
        self.panes = {}
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_")}
        self.env.update(FAKE_HERDR_DIR=tmp.name,
                        PATH=fake_herdr.install(os.path.join(tmp.name, "bin")) + os.pathsep + os.environ["PATH"],
                        HERDR_ENV="1", HERDR_PANE_ID="w0:p1", HERDR_SKILLS_DATA_HOME=tmp.name)
        with open(os.path.join(self.data, "agents.json"), "w") as f:
            json.dump({name: {"pane": f"wf1:p{i}", "orchestrator_pane": owner}
                       for i, (name, owner) in enumerate([("a", "w0:p1"), ("b", "w0:p1"), ("other", "w0:p2"),
                                                         ("legacy", None)], 1)}, f)

    def pending(self, number, **tokens):
        tokens["stop_seq" if "stop" in tokens else "seq"] = "12"
        raw = {"hpw_12_" + k: v for k, v in tokens.items()}
        if "stop" in tokens:
            raw["hpw_mark"] = "12"
        self.panes[f"wf1:p{number}"] = {"tokens": raw}
        with open(self.path, "w") as f:
            json.dump({"panes": self.panes}, f)

    def prompt(self, event=None, **env):
        # Exercise the same dispatcher that sees worker reports and pre-tool events.
        cmd = [sys.executable, "-S", PROMPT, "--agent", "claude", "user-prompt-submit"]
        r = subprocess.run(cmd, env=dict(self.env, **env),
                           input=json.dumps(event or {}), capture_output=True, text=True, timeout=2, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_pre_upgrade_prompt_registration(self):
        """A user setting points at the installed path until the next registration.

        Compare complete stdout, including the wrapper Claude expects around its note.
        A forwarding command that merely exits successfully would hide unread reports.
        """
        self.pending(1, kind="result")
        old = os.path.join(os.path.dirname(PROMPT), "prompt.py")
        cmd = [sys.executable, "-S", old, "claude"]
        r = subprocess.run(cmd, input="{}", text=True, capture_output=True, env=self.env, check=True)
        self.assertEqual(r.stdout, self.prompt())

    def test_reminder_lists_kind_and_replacements_without_clearing(self):
        self.pending(1, kind="question", replaces="2")
        self.pending(2, stop="limit")
        self.pending(3, kind="result")
        self.pending(4, kind="result")
        expected = ["Unread worker reports. Take them with wait.py without --name.",
                    "- a: question (2 replaced)", "- b: stopped (0 replaced)"]
        output = json.loads(self.prompt())["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "UserPromptSubmit")
        self.assertEqual(output["additionalContext"].splitlines(), expected)
        with open(self.path) as f:
            self.assertEqual(json.load(f)["panes"], self.panes)
        self.assertIn("- other: result", self.prompt(HERDR_PANE_ID="w0:p2"))

    def test_reminder_ignores_handled_tokens(self):
        self.pending(1, kind="question")
        self.pending(2, stop="limit")
        path = os.path.join(self.data, "agents.json")
        with open(path) as stream:
            entries = json.load(stream)
        for position in (11, 12, 13):
            for name in ("a", "b"):
                entries[name]["cursor"] = {"pane": entries[name]["pane"], "declared": position, "mark": position}
            with open(path, "w") as stream:
                json.dump(entries, stream)
            with self.subTest(position=position):
                reminder = self.prompt()
                self.assertEqual("- a: question" in reminder, position < 12)
                self.assertEqual("- b: stopped" in reminder, position < 12)

    def test_silent_without_unread_reports(self):
        self.pending(3, kind="result")
        self.assertEqual(self.prompt(), "")

    def test_silent_in_workers_outside_herdr_and_while_off(self):
        self.pending(1, kind="result")
        self.assertEqual(self.prompt(HERDR_PW_WORKER="a"), "")
        self.assertEqual(self.prompt(HERDR_ENV=""), "")
        self.assertEqual(self.prompt(HERDR_PANE_ID=""), "")
        self.assertEqual(self.prompt({"agent_id": "subagent"}), "")
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"hooks": "off"}, f)
        self.assertEqual(self.prompt(), "")


if __name__ == "__main__":
    unittest.main()
