"""Tests for scripts/dialogs.py: the dialogs an agent opens on its screen and ordinary idle screens, recorded
2026-12-07..12 in tests/fixtures/screens/. Run from the repo root:
python3 -m unittest discover -s skills/herdr-parallel-worktree/tests -v
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
import dialogs  # noqa: E402

SCREENS = os.path.join(HERE, "fixtures", "screens")
DIALOGS = {
    "claude-add-dir-trust.txt": "This session hasn't worked here before. Is this a directory you created or one you "
                                "trust?",
    "claude-folder-trust.txt": "Quick safety check: Is this a project you created or one you trust? (Like your own "
                               "code, a well-known open source project, or work from your team).",
    # the log started inside the question's line: what is left of it is still the question
    "claude-repo-trust.txt": "ct you created or one you trust? (Like your own code, a well-known open source project, "
                             "or work from your team). If not, take a moment to review what's in this folder first.",
    "claude-proceed.txt": "Do you want to proceed?",
    "codex-folder-trust.txt": "Trust this folder? Codex can read, edit, and run files here, subject to your "
                              "permission settings. Folder settings can run code automatically, even without a model "
                              "request. Continue only if you trust these files. Your trust decision will be saved.",
    "agy-folder-trust.txt": "Do you trust the contents of this project?",
}
IDLE = ("claude-idle.txt", "codex-idle.txt", "agy-idle.txt")


def read(name):
    with open(os.path.join(SCREENS, name), encoding="utf-8") as f:
        return "worker output above\n\n" + f.read()


class DialogsTest(unittest.TestCase):
    def test_fixtures_are_all_covered(self):
        self.assertEqual(sorted(os.listdir(SCREENS)), sorted([*DIALOGS, *IDLE]))

    def test_dialog_screens(self):
        for name, line in DIALOGS.items():
            with self.subTest(screen=name):
                self.assertEqual(dialogs.open_dialog(read(name)), line)

    def test_idle_screens(self):
        for name in IDLE:
            with self.subTest(screen=name):
                self.assertIsNone(dialogs.open_dialog(read(name)))

    def test_question_cut_off_gives_the_first_option(self):
        # the dialog is taller than the screen: no question line is left, only a sentence about trust
        screen = " Saying yes trusts that whole repository.\n\n ❯ No, exit\n   Yes, I trust this folder\n"
        self.assertEqual(dialogs.open_dialog(screen), "❯ No, exit")

    def test_dialog_shapes(self):
        # a question that starts with a choice word, right above its options
        self.assertEqual(dialogs.open_dialog("Allow calling this tool?\n> Yes, allow once\n  No\n"),
                         "Allow calling this tool?")
        self.assertEqual(dialogs.open_dialog("  Trust this folder? Codex can read files here.\n› 1. Trust and continue\n"
                                             "  2. Back to Agent Command Center\n  enter continue · esc back\n"),
                         "Trust this folder? Codex can read files here.")
        # approval titles worded otherwise
        self.assertEqual(dialogs.open_dialog("Would you like to make the following edits?\n› 1. Yes, proceed\n"
                                             "  2. No, and tell Codex what to do differently\n"),
                         "Would you like to make the following edits?")
        self.assertEqual(dialogs.open_dialog("Run this command?\n> Yes\n  No\n"), "Run this command?")
        # options too long for the screen go on in the next line
        wrapped = (" Do you want to proceed?\n ❯ 1. Yes\n   2. Yes, and don't ask again for rm commands in\n"
                   "      /tmp/probe/worktree\n   3. No, and tell Claude what to do\n      differently (esc)\n\n"
                   " Esc to cancel\n")
        self.assertEqual(dialogs.open_dialog(wrapped), "Do you want to proceed?")

    def test_not_dialogs(self):
        # a prompt's words in the brief or a diff, with no choices under them
        self.assertIsNone(dialogs.open_dialog("Commit your work. Do not push or open a pull request.\n$ "))
        self.assertIsNone(dialogs.open_dialog('+    "Do you want to proceed?",\n+    "Trust this folder?"\n'
                                              "\n> Ready for your next instruction\n"))
        # choices with no trust or confirmation question above them
        self.assertIsNone(dialogs.open_dialog("Pick a colour\n❯ 1. Red\n  2. Blue\n"))
        # a lone selected choice is not a block
        self.assertIsNone(dialogs.open_dialog("Do you want to proceed?\n❯ Yes\n\nworking...\n"))
        # a dialog's text the worker printed, with the agent's input line and status under it
        self.assertIsNone(dialogs.open_dialog("  Trust this folder?\n  › 1. Trust and continue\n  2. Back\n"
                                              "› Ask Codex to do anything\n  GPT low · /tmp/w\n"))
        # a dialog's text in claude's reply, right above its empty input line
        self.assertIsNone(dialogs.open_dialog("⏺ Do you want to proceed?\n  ❯ 1. Yes\n    2. No\n❯ \n"
                                              "  ⏵⏵ auto mode on\n"))
        # a footer line that reads like a choice does not hide the dialog above it
        self.assertEqual(dialogs.open_dialog("Do you want to proceed?\n❯ 1. Yes\n  2. No\nNo sandbox\n"),
                         "Do you want to proceed?")
        # a dialog far above the bottom of the screen was answered long ago
        old = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n" + "".join(f"line {i}\n" for i in range(12))
        self.assertIsNone(dialogs.open_dialog(old))


if __name__ == "__main__":
    unittest.main()
