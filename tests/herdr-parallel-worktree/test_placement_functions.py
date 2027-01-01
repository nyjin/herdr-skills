"""Placement and pane errors belong to the caller."""
import os
import sys
import unittest
from unittest.mock import patch

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import place  # noqa: E402
import worker_pane  # noqa: E402


@patch.dict(os.environ, HERDR_WORKSPACE_ID="w0")
class PlacementFunctions(unittest.TestCase):
    @patch.object(place.git_cli, "run", side_effect=[(0, "/repo", ""), (0, "abc", "")])
    def test_existing_branch_with_base(self, run):
        with self.assertRaisesRegex(place.PlaceError, "already exists: nothing was created"):
            place.add("/repo", "worker", "topic", base="HEAD")

    @patch.object(place.git_cli, "run", return_value=(128, "", "outside git"))
    def test_where_outside_git(self, run):
        self.assertEqual(place.where(SKILL_DIR), {"placement": "tab", "space": "w0", "why": "outside git",
                                                "root_tab": None, "root_pane": None})

    def test_invalid_quiet_override_is_a_pane_error(self):
        with self.assertRaisesRegex(worker_pane.PaneError, "argument --quiet-ms: invalid int value: 'bad'"):
            worker_pane.quiet_ms("bad")

    def test_quiet_override_can_be_zero(self):
        self.assertEqual(worker_pane.quiet_ms("0"), 0)
        self.assertEqual(worker_pane.quiet_ms(""), worker_pane.Spec.quiet_ms)

    @patch("worker_pane.herdr_cli.result", side_effect=[{}, RuntimeError("create failed")])
    def test_failed_tab_creation(self, result):
        spec = worker_pane.Spec("w0", "/repo", "worker", 0, quiet_ms=0)
        with self.assertRaisesRegex(worker_pane.PaneError, "create failed"):
            worker_pane.open_tab(spec)


class PaneInterrupts(unittest.TestCase):
    def test_interrupt_stops_recovery(self):
        spec = worker_pane.Spec("w0", "/repo", "worker", 0, root_tab="t", root_pane="p")
        for command in (("pane", "split"), ("pane", "close"), ("tab", "rename")):
            with self.subTest(command=command):
                self.check_interrupt(spec, command)

    def check_interrupt(self, spec, command):
        import start

        calls = []

        def interrupt(*args, **kwargs):
            calls.append(args[:2])
            if args[:2] == command:
                raise start.Failed("interrupted")
            if args[:2] == ("pane", "split"):
                return {"pane": {"pane_id": "new"}}
            return {"tab": {"pane_count": 2}}

        with patch.object(worker_pane, "settle", return_value=(True, [], [], None, True)), \
                patch.object(worker_pane, "root_tab_unfit", return_value=None), \
                patch.object(worker_pane, "shell_ready", return_value=True), \
                patch.object(worker_pane, "idle_now", return_value=True), \
                patch.object(worker_pane, "other_reaction", return_value=False), \
                patch.object(worker_pane.herdr_cli, "result", interrupt), self.assertRaises(start.Failed):
            worker_pane.open_tab(spec)
        self.assertEqual(calls[-1], command)
        self.assertEqual(calls.count(command), 1)
