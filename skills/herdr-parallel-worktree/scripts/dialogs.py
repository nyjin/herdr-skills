"""The dialogs an agent opens on its screen before or during a turn, which herdr may report as `idle`.

Seen on 2026-12-07..12 (tests/fixtures/screens/): claude's trust questions for a folder added with --add-dir, for a
project and for a repository, its "Do you want to proceed?" approval, codex's folder trust and agy's project trust.
On 2026-12-12 herdr reported claude's --add-dir question as `idle`, so start.py and send.py read the screen
themselves: typing into a dialog answers it.

The rule does not depend on a question's exact wording or on how far its options sit under it (claude's repository
trust puts two paragraphs between them). Near the bottom of the screen there must be a block of option lines:
adjacent lines whose text is a choice (Yes, No, Trust, Continue, Back, Allow, Deny, exit... or a numbered choice;
a line asking a question is not one), one of them marked selected (`❯`, `›` or `>`), at least two of them, with
at most a few footer lines under the block and no input line (a line starting with a marker, empty after it or
not) among those. An option too long for the screen may go on in a line indented past the option's text. Above
the block there must be a trust or confirmation question (trust, proceed, permission, allow, "Do you", "Is this",
"Would you", "Run this"). So an agent's input line with its status lines under it is not a dialog, nor are a
prompt's words quoted in a brief or a diff.
"""
import re

MARKER = "❯›>"
SELECTED = re.compile(rf"^\s*[{MARKER}]\s*\S")
INPUT = re.compile(rf"^\s*[{MARKER}](?:\s|$)")   # an agent's input line, claude's empty one too
OPTION = re.compile(rf"^(\s*(?:[{MARKER}]\s*)?)(?:\d+[.)]\s+\S|(?:yes|no|trust|continue|back|allow|deny|exit|"
                    r"cancel|always|don't|skip)\b)", re.IGNORECASE)
NUMBERED = re.compile(rf"^\s*(?:[{MARKER}]\s*)?\d+[.)]\s")
QUESTION = re.compile(r"\btrust|\bproceed\b|\bpermission|\ballow\b|\bdo you\b|\bis this\b|\bwould you\b|"
                      r"\brun this\b", re.IGNORECASE)
BOTTOM = 25   # lines from the bottom of the screen a dialog is looked for in
AFTER = 4     # lines under the option block its footer may take


def option_text_column(line):
    """Where the text of an option line starts (after its marker), or None when the line is not an option."""
    m = OPTION.match(line)
    if not m or ("?" in line and not NUMBERED.match(line)):   # "Allow calling this tool?" asks, it is no choice
        return None
    return len(m.group(1))


def continues(line, column):
    """Whether `line` is the wrapped rest of an option whose text starts at `column`."""
    indent = len(line) - len(line.lstrip())
    return bool(line.strip()) and indent > column and "?" not in line and not INPUT.match(line)


def open_dialog(screen):
    """The question line of the dialog open on `screen` (herdr's visible text), or the first line of its options
    when the question is cut off; None when no dialog is open."""
    lines = [line.rstrip() for line in (screen or "").splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    lines = lines[-BOTTOM:]
    blocks, column = [], None   # runs of option lines, each option with its wrapped rest: [start, end]
    for i, line in enumerate(lines):
        own = option_text_column(line)
        if own is not None or (column is not None and continues(line, column)):
            if blocks and blocks[-1][1] == i - 1:
                blocks[-1][1] = i
            else:
                blocks.append([i, i])
            column = own if own is not None else column
        else:
            column = None
    for start, end in reversed(blocks):
        if end < len(lines) - 1 - AFTER:
            return None   # the lowest block that could be a dialog's is above the footer's reach
        below, above = lines[end + 1:], lines[:start]
        if any(INPUT.match(l) for l in below):
            return None   # an input line under it: the agent is at its prompt
        options = [l for l in lines[start:end + 1] if option_text_column(l) is not None]
        if len(options) < 2 or not any(SELECTED.match(l) for l in options):
            continue      # a footer line that reads like a choice: look higher
        if not any(QUESTION.search(l) for l in above):
            return None
        asked = [l for l in above if "?" in l and QUESTION.search(l)]
        return (asked[-1] if asked else options[0]).strip()
    return None
