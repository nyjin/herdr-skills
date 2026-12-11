"""Tests for scripts/dialogs.py: the dialogs an agent opens on its screen, recorded 2026-12-07..12 in
tests/fixtures/screens/. Run from the repo root: python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import dialogs  # noqa: E402

SCREENS = os.path.join(HERE, "fixtures", "screens")
EXPECTED = {
    "claude-add-dir-trust.txt": "This session hasn't worked here before. Is this a directory you created or one you "
                                "trust?",
    "claude-folder-trust.txt": "Quick safety check: Is this a project you created or one you trust? (Like your own "
                               "code, a well-known open source project, or work from your team).",
    "claude-proceed.txt": "Do you want to proceed?",
    "codex-folder-trust.txt": "Trust this folder? Codex can read, edit, and run files here, subject to your "
                              "permission settings.",
    "agy-folder-trust.txt": "Do you trust the contents of this project?",
}


class DialogsTest(unittest.TestCase):
    def test_open_dialog_screens(self):
        self.assertEqual(sorted(os.listdir(SCREENS)), sorted(EXPECTED))
        for name, line in EXPECTED.items():
            with open(os.path.join(SCREENS, name), encoding="utf-8") as f:
                screen = "worker output above\n\n" + f.read()
            with self.subTest(screen=name):
                self.assertEqual(dialogs.open_dialog(screen), line)
        # an ordinary idle screen, and a prompt's words in the brief or a diff with no choices under them
        self.assertIsNone(dialogs.open_dialog("Commit your work. Do not push or open a pull request.\n$ "))
        self.assertIsNone(dialogs.open_dialog('+    "Do you want to proceed?",\n+    "Trust this folder?"\n'
                                              "\n> Ready for your next instruction\n"))


if __name__ == "__main__":
    unittest.main()
