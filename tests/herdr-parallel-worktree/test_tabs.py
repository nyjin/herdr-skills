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

SCRIPTS = os.path.join(SKILL_DIR, "scripts")
sys.path.insert(0, SCRIPTS)
import tabs  # noqa: E402


def entry(name, **over):
    e = {"name": name, "agent": "claude", "model": None, "effort": None, "mode": "worktree", "pane": "w1:p1",
         "tab": "w1:t1", "home": "/wt", "started_at": 1000,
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

    def test_first_marker_binds_the_session_even_after_a_missed_start(self):
        tabs.record(entry("a", hooks_live=False))
        self.assertTrue(tabs.take_marker("a", "s1"))
        self.assertFalse(tabs.take_marker("a", "s2"))
        self.assertEqual((tabs.get("a")["session"], tabs.get("a")["hooks_live"]), ("s1", True))
        self.assertFalse(tabs.take_marker("nobody", "s4"))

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
