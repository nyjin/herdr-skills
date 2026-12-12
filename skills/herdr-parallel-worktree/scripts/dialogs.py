"""The dialogs an agent opens on its screen before or during a turn, which herdr may report as `idle`.

Seen on 2026-12-07..12 (tests/fixtures/screens/): claude's trust questions for a folder added with --add-dir, for a
project and for a repository, its "Do you want to proceed?" approval, codex's folder trust and agy's project trust.
On 2026-12-12 herdr reported claude's --add-dir question as `idle`, so start.py and send.py read the screen
themselves: typing into a dialog answers it.

The rule does not depend on a question's wording or on how far its options sit under it (claude's repository trust
puts two paragraphs between them). Near the bottom of the screen there must be a block of option lines: adjacent
lines whose text is a choice (Yes, No, Trust, Continue, Back, Allow, Deny, exit... or a numbered choice), one of
them marked selected (`❯`, `›` or `>`), at least two of them, with at most a few footer lines under the block and
no input line (a line starting with a marker) among those. Above the block there must be a trust or confirmation
question (trust, proceed, permission, "Do you", "Is this"). So an agent's input line with its status lines under
it is not a dialog, nor are a prompt's words quoted in a brief or a diff.
"""
import re

MARKER = "❯›>"
SELECTED = re.compile(rf"^\s*[{MARKER}]\s*\S")
OPTION = re.compile(rf"^\s*(?:[{MARKER}]\s*)?(?:\d+[.)]\s+\S|(?:yes|no|trust|continue|back|allow|deny|exit|cancel|"
                    r"always|don't|skip)\b)", re.IGNORECASE)
QUESTION = re.compile(r"\btrust|\bproceed\b|\bpermission|\bdo you\b|\bis this\b", re.IGNORECASE)
BOTTOM = 25   # lines from the bottom of the screen a dialog is looked for in
AFTER = 4     # lines under the option block its footer may take


def open_dialog(screen):
    """The question line of the dialog open on `screen` (herdr's visible text), or the first line of its options
    when the question is cut off; None when no dialog is open."""
    lines = [line.rstrip() for line in (screen or "").splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    lines = lines[-BOTTOM:]
    end = len(lines) - 1
    while end >= max(0, len(lines) - 1 - AFTER):   # the block's last line is one of the last AFTER + 1 lines
        if not OPTION.match(lines[end]):
            end -= 1
            continue
        start = end
        while start > 0 and OPTION.match(lines[start - 1]):
            start -= 1
        block, below, above = lines[start:end + 1], lines[end + 1:], lines[:start]
        if any(SELECTED.match(l) for l in below):
            return None   # an input line under it: the agent is at its prompt
        if len(block) < 2 or not any(SELECTED.match(l) for l in block):
            end = start - 1   # a footer line that reads like a choice: look higher
            continue
        if not any(QUESTION.search(l) for l in above):
            return None
        asked = [l for l in above if "?" in l and QUESTION.search(l)]
        return (asked[-1] if asked else block[0]).strip()
    return None
