"""Shared Markdown and CLI-help readers for skill contract tests."""
import os
import re
import subprocess
import sys

from skill_paths import SKILL_DIR

SKILL_MD = os.path.join(SKILL_DIR, "SKILL.md")
REFS = os.path.join(SKILL_DIR, "references")
BRIEF_TEMPLATE = os.path.join(SKILL_DIR, "assets", "brief-template.md")
OPTION = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
WORKERS_CALL = re.compile(r'workers\.py"?\s+([a-z][a-z-]*)\b([^\n`)|;&]*)')
START_CALL = re.compile(r'start\.py"?([^\n`)|;&]*)')


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def doc_paths():
    yield SKILL_MD
    yield BRIEF_TEMPLATE
    for f in sorted(os.listdir(REFS)):
        if f.endswith(".md"):
            yield os.path.join(REFS, f)


def help_text(script, sub=None):
    env = dict(os.environ)
    env.pop("HERDR_PW_WORKER", None)   # start.py refuses inside a worker
    r = subprocess.run([sys.executable, script, *([sub] if sub else []), "--help"], capture_output=True, text=True,
                       env=env, check=False)
    assert r.returncode == 0, r.stderr
    return r.stdout


def section(text, heading):
    """The body of the level-2 section whose heading starts with `heading`, up to the next level-2 heading."""
    m = re.search(r"^## " + re.escape(heading) + r".*?$(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    return m.group(1) if m else ""


FENCE = re.compile(r"^\s*(`{3,}|~{3,})(\S*)")


def markdown_parts(text):
    """Yield (language, lines) for each fenced block and the prose between them (language None)."""
    fence, language, lines = "", None, []
    for line in text.splitlines():
        marker = FENCE.match(line)
        if marker and not fence:
            yield None, lines
            fence, language, lines = marker[1], marker[2], []
        elif marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not marker[2]:
            yield language, lines
            fence, language, lines = "", None, []
        else:
            lines.append(line)
    if lines:
        yield language, lines
