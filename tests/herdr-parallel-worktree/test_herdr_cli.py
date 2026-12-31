"""Result and error handling for herdr's JSON replies."""
import os
import sys
import unittest
from unittest.mock import patch

from skill_paths import SKILL_DIR

sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
import herdr_cli  # noqa: E402

SUCCESS = ({"result": {"x": 1}}, 0, "…")
ERROR = ({"error": {"code": "pane_not_found", "message": "no pane"}}, 1, "…")
NO_JSON = (None, 1, "boom")


class HerdrCliTest(unittest.TestCase):
    @patch.object(herdr_cli, "reply", return_value=SUCCESS)
    def test_result_returns_result(self, reply):
        self.assertEqual(herdr_cli.result("pane", "get", "w1:p1", timeout=30), {"x": 1})
        reply.assert_called_once_with(("pane", "get", "w1:p1"), 30)

    @patch.object(herdr_cli, "reply", return_value=ERROR)
    def test_result_raises_with_code(self, reply):
        with self.assertRaises(herdr_cli.HerdrError) as caught:
            herdr_cli.result("pane", "get", "w1:p1")
        self.assertEqual(caught.exception.code, "pane_not_found")
        self.assertEqual(caught.exception.message, "no pane")
        self.assertEqual(str(caught.exception), "herdr pane get: pane_not_found")

    @patch.object(herdr_cli, "reply")
    def test_result_without_json_keeps_output(self, reply):
        for data, rc, output in (NO_JSON, ({}, 1, "x" * 201), (None, None, "missing")):
            reply.return_value = data, rc, output
            with self.assertRaises(herdr_cli.HerdrError) as caught:
                herdr_cli.result("tab", "create")
            self.assertIsNone(caught.exception.code)
            self.assertEqual(caught.exception.message, output[:200])
            self.assertEqual(str(caught.exception), f"herdr tab create: {output[:200]}")

    @patch.object(herdr_cli, "reply", side_effect=[SUCCESS, ERROR, NO_JSON])
    def test_call_unchanged(self, reply):
        self.assertEqual(herdr_cli.call("pane", "get"), ({"x": 1}, None))
        self.assertEqual(herdr_cli.call("pane", "get"), (None, "pane_not_found"))
        self.assertEqual(herdr_cli.call("tab", "create"), (None, herdr_cli.UNAVAILABLE))

    @patch.object(herdr_cli, "reply", return_value=({}, 0, ""))
    def test_silent_report_metadata(self, reply):
        self.assertEqual(herdr_cli.call("pane", "report-metadata", "w1:p1"), ({}, None))
