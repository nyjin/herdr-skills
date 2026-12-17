"""Tests for scripts/tabs.py, the registry of every tab the skill starts, in a temporary DATA_DIR.
Run from the repo root: python3 -m unittest discover -s tests/herdr-parallel-worktree -v
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from skill_paths import SKILL_DIR

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(SKILL_DIR, "scripts")
sys.path.insert(0, SCRIPTS)
import tabs  # noqa: E402


def entry(name, **over):
    e = {"name": name, "agent": "claude", "model": None, "effort": None, "mode": "worktree", "pane": "w1:p1",
         "tab": "w1:t1", "home": "/wt", "result_path": None, "started_at": 1000, "marker_until": 5000,
         "session": None, "hooks_live": None}
    e.update(over)
    return e


class TabsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = mock.patch.dict(os.environ, {"HERDR_SKILLS_DATA_HOME": self.tmp})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_close_marker_only_when_none_arrived(self):
        # start.py gives up waiting: a marker taken meanwhile stands
        tabs.record(entry("a"))
        self.assertTrue(tabs.close_marker("a", 9000))
        self.assertEqual((tabs.get("a")["hooks_live"], tabs.get("a")["marker_until"]), (False, 9000))
        self.assertFalse(tabs.take_marker("a", "s", 9500))
        tabs.record(entry("b", hooks_live=True, session="s"))
        self.assertFalse(tabs.close_marker("b", 9000))
        self.assertTrue(tabs.get("b")["hooks_live"])

    def test_record_get_update_drop(self):
        self.assertIsNone(tabs.get("a"))
        tabs.record(entry("a"))
        self.assertEqual(tabs.get("a"), entry("a"))
        self.assertEqual(tabs.update("a", pane="w1:p2")["pane"], "w1:p2")
        self.assertEqual(tabs.get("a")["pane"], "w1:p2")
        self.assertIsNone(tabs.update("nobody", pane="x"))
        tabs.drop("a")
        self.assertIsNone(tabs.get("a"))
        self.assertEqual(tabs.registry_path(), os.path.join(self.tmp, "herdr-parallel-worktree", "agents.json"))

    def test_marker_taken_once_within_its_window(self):
        tabs.record(entry("a"))
        self.assertTrue(tabs.take_marker("a", "s1", 4000))
        self.assertFalse(tabs.take_marker("a", "s2", 4500))
        self.assertEqual((tabs.get("a")["session"], tabs.get("a")["hooks_live"]), ("s1", True))
        tabs.record(entry("b"))
        self.assertFalse(tabs.take_marker("b", "s3", 5001))
        self.assertIsNone(tabs.get("b")["session"])
        self.assertFalse(tabs.take_marker("nobody", "s4", 0))

    def test_concurrent_records_keep_both(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import tabs\n"
                "for i in range(40): tabs.record({'name': sys.argv[2] + str(i)})")
        procs = [subprocess.Popen([sys.executable, "-c", code, SCRIPTS, prefix]) for prefix in ("x", "y")]
        for p in procs:
            self.assertEqual(p.wait(), 0)
        for prefix in ("x", "y"):
            for i in range(40):
                self.assertIsNotNone(tabs.get(f"{prefix}{i}"), f"{prefix}{i}")


if __name__ == "__main__":
    unittest.main()
