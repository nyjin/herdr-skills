"""Claude turn-end reminders for owned workers."""
import json
import os
import subprocess
import tempfile
import unittest

import fake_herdr
from doc_test_support import SKILL_MD, read
from pure_support import worker_record
from skill_paths import HOOK, SKILL_DIR

ENTRY = os.path.join(SKILL_DIR, "scripts", "hook.py")


class WaitNoteTest(unittest.TestCase):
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
        self.workers = [("a", "w0:p1"), ("b", "w0:p1"), ("other", "w0:p2"), ("legacy", None)]

    def launch(self, number, **fields):
        name, owner = self.workers[number - 1]
        pane = f"wf1:p{number}"
        self.panes[pane] = worker_record(name, pane_id=pane, orchestrator_pane=owner, **fields)
        with open(self.path, "w") as f:
            json.dump({"panes": self.panes}, f)

    def pending(self, number, **tokens):
        tokens["stop_seq" if "stop" in tokens else "seq"] = "12"
        raw = {"hpw_12_" + k: v for k, v in tokens.items()}
        if "stop" in tokens:
            raw["hpw_mark"] = "12"
        self.launch(number, tokens=raw, agent_status="idle")

    def stop(self, event=None, **env):
        # Exercise the same dispatcher that sees worker reports and pre-tool events.
        cmd = [*HOOK, ENTRY, "--agent", "claude", "stop"]
        r = subprocess.run(cmd, env=dict(self.env, **env),
                           input=json.dumps({"background_tasks": []} if event is None else event),
                           capture_output=True, text=True, timeout=2, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_skip_before_listing_panes(self):
        from unittest.mock import patch

        from hpw.hooks import wait_note
        with patch.dict(os.environ, self.env), patch.object(wait_note.metadata, "live") as read:
            for event in ({}, {"stop_hook_active": True, "background_tasks": []},
                          {"background_tasks": [{"status": "running", "command": 'python3 "/a b/wait.py"'}]}):
                self.assertIsNone(wait_note.output(event, "w0:p1"))
            read.assert_not_called()
        for event in ({}, {"stop_hook_active": True, "background_tasks": []}):
            self.assertEqual(self.stop(event), "")
        self.assertEqual(fake_herdr.calls(self.env["FAKE_HERDR_DIR"]), [])

    def test_background_tasks(self):
        with open(os.path.join(os.path.dirname(__file__), "fixtures", "hook-inputs", "claude-stop-background.json")) as f:
            event = json.load(f)
        self.pending(1, kind="result")
        documented, = (line for line in read(SKILL_MD).splitlines() if '/scripts/wait.py"' in line)
        task = {"status": "running"}
        event["background_tasks"].append(task)
        for command in (documented.replace("<skill directory>", "/a b"), 'python3 "/a b/wait.py" --plain',
                        "cd repo && python3 -S ./wait.py --plain"):
            with self.subTest(command=command):
                task["command"] = command
                self.assertEqual(self.stop(event), "")
        self.assertEqual(fake_herdr.calls(self.env["FAKE_HERDR_DIR"]), [])
        task["status"] = "completed"
        self.assertIn("Workers: a.", self.stop(event))
        for command in ('uv run --quiet --script "/x/other.py" wait.py', "echo wait.py",
                        "uv run check_cli.py --script scripts/wait.py",
                        "uv run ruff check scripts/wait.py", "python3 -m mypy scripts/wait.py"):
            with self.subTest(command=command):
                task.update(status="running", command=command)
                self.assertIn("No wait.py", self.stop(event))

    def test_older_running_worker_without_launch_tokens_is_unknown(self):
        with open(self.path, "w") as stream:
            json.dump({"panes": {"wf1:p1": {"agent": "claude", "agent_status": "working"}}}, stream)
        self.assertEqual(self.stop(), "")

    def test_live_workers_without_reports(self):
        from hpw.hooks import wait_note
        for status in (*wait_note.herdr_cli.LIVE, "idle", "done"):
            self.launch(1, agent_status=status)
            self.assertEqual(bool(self.stop()), status in wait_note.herdr_cli.LIVE)

    def test_note_lists_only_owned_workers_without_claiming(self):
        self.pending(1, kind="question", replaces="2")
        self.pending(2, stop="limit")
        self.pending(3, kind="result")
        self.pending(4, kind="result")
        output = json.loads(self.stop())["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "Stop")
        text = output["additionalContext"]
        for phrase in ("Workers: a, b.", "No wait.py", "background", "without --name", "asked", "stop waiting"):
            self.assertIn(phrase, text)
        with open(self.path) as f:
            self.assertEqual(json.load(f)["panes"], self.panes)
        self.assertIn("Workers: other.", self.stop(HERDR_PANE_ID="w0:p2"))

    def test_reminder_ignores_handled_tokens(self):
        self.pending(1, kind="question")
        self.pending(2, stop="limit")
        for position in (11, 12, 13):
            for pane in self.panes.values():
                pane["tokens"]["hpw_cursor"] = f"d{position};m{position}"
            with open(self.path, "w") as stream:
                json.dump({"panes": self.panes}, stream)
            with self.subTest(position=position):
                reminder = self.stop()
                self.assertEqual("Workers: a, b." in reminder, position < 12)
                self.assertEqual(bool(reminder), position < 12)

    def test_one_listing_skips_closed_workers(self):
        self.pending(1, kind="result")
        self.pending(2, kind="question")
        with open(self.path, "w") as stream:
            json.dump({"panes": self.panes, "closed_tabs": ["wf1:t2"]}, stream)
        reminder = self.stop()
        self.assertIn("Workers: a.", reminder)
        self.assertEqual(fake_herdr.calls(self.env["FAKE_HERDR_DIR"]), [["pane", "list"]])

    def test_no_workers_needs_one_listing(self):
        self.assertEqual(self.stop(HERDR_PANE_ID="w0:p9"), "")
        self.assertEqual(fake_herdr.calls(self.env["FAKE_HERDR_DIR"]), [["pane", "list"]])

    def test_silent_when_herdr_unavailable(self):
        self.pending(1, kind="result")
        self.assertEqual(self.stop(PATH=self.data), "")

    def test_ignores_foreign_malformed_tokens(self):
        self.panes["wf1:p3"] = {"tokens": "malformed", "agent_status": "working"}
        self.pending(1, kind="result")
        self.assertIn("Workers: a.", self.stop())

    def test_silent_in_workers_outside_herdr_and_while_off(self):
        self.pending(1, kind="result")
        self.assertEqual(self.stop(HERDR_PW_WORKER="a"), "")
        self.assertEqual(self.stop({"agent_id": "child", "background_tasks": []}), "")
        self.assertEqual(self.stop(HERDR_ENV=""), "")
        self.assertEqual(self.stop(HERDR_PANE_ID=""), "")
        with open(os.path.join(self.data, "config.json"), "w") as f:
            json.dump({"hooks": "off"}, f)
        self.assertEqual(self.stop(), "")
        self.assertEqual(fake_herdr.calls(self.env["FAKE_HERDR_DIR"]), [])


if __name__ == "__main__":
    unittest.main()
