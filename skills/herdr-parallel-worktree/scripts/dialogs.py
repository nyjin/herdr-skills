"""The dialogs an agent opens on its screen before or during a turn, which herdr may report as `idle`.

Seen on 2026-12-07..12 (tests/fixtures/screens/): claude's trust questions for a folder added with --add-dir and
for a project, its "Do you want to proceed?" approval, codex's folder trust and agy's project trust. On 2026-12-12
herdr reported claude's --add-dir question as `idle`, so start.py and send.py read the screen themselves: typing
into a dialog answers it.

A prompt's words alone are not a dialog: the brief start.py prints in the tab, or a diff the worker shows, may
quote them. So the prompt must stand as plain words (not inside quotes or code: whitespace or the line's edge on
both sides) near the bottom of the screen, with a choice under it (a line starting with the selector `❯` or `>`,
within a few lines).
"""
import re

PROMPTS = (
    "Is this a directory you created or one you trust?",
    "Is this a project you created or one you trust?",
    "Do you want to proceed?",
    "Trust this folder?",
    "Do you trust the contents of this project?",
)
PROMPT = re.compile(r"(?:^|(?<=\s))(?:" + "|".join(re.escape(p) for p in PROMPTS) + r")(?=\s|$)")
SELECTOR = re.compile(r"^\s*[❯>]\s*\S")
BOTTOM = 25   # lines from the bottom of the screen a dialog is looked for in
BELOW = 4     # lines under the prompt its first choice may be on


def open_dialog(screen):
    """The prompt line of the dialog open on `screen` (herdr's visible text), or None."""
    lines = [line.rstrip() for line in (screen or "").splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    lines = lines[-BOTTOM:]
    for i, line in enumerate(lines):
        if PROMPT.search(line) and any(SELECTOR.match(l) for l in lines[i + 1:i + 1 + BELOW]):
            return line.strip()
    return None
