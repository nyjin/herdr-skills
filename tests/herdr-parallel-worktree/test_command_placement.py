"""Design 12: command rows belong to the using document, or SKILL.md for shared commands."""
import re
import unittest
from collections import defaultdict
from pathlib import Path

from doc_test_support import markdown_parts
from skill_paths import SKILL_DIR

SKILL = "SKILL.md"
LABEL = re.compile(r"[a-z][\w-]*\.py(?: (?:--)?[a-z][\w-]*)?")
SCRIPT = re.compile(r"(?<![\w.-])(?P<name>[a-z][\w-]*\.py)(?![\w.-])\"?")
INLINE = re.compile(r"`([^`\n]+)`")
SHELLS = ("", "bash", "sh", "zsh", "shell")


def row_labels(line):
    """A command table's first cell holds one or more script command labels."""
    if not line.startswith("|"):
        return set()
    return {code for code in INLINE.findall(line.split("|", 2)[1]) if LABEL.fullmatch(code)}


def mode_matches(mode, first, rest):
    if mode.startswith("--"):
        return bool(re.search(r"(?:^|\s)" + re.escape(mode) + r"(?:\s|$)", rest))
    return first == mode


def command_key(script, rest, labels):
    """Match the row's mode/subcommand, falling back to the script's general row."""
    first = re.split(r"\s+", rest, maxsplit=1)[0]
    for label in labels:
        if label.startswith(script + " ") and mode_matches(label.split(" ", 1)[1], first, rest):
            return label
    return script if script in labels else None


def unlisted_call(script, rest, labels):
    """An inline command with arguments, without a more specific row to disambiguate it."""
    if rest == "--help" or any(label.startswith(script + " ") for label in labels):
        return False
    return bool(re.search(r"(?:^|\s)--[a-z]", rest))


def commands(snippet, labels, shell=False):
    """Commands named or invoked in a code span, distinguishing subcommands and modes."""
    for match in SCRIPT.finditer(snippet):
        script = match["name"]
        rest = re.split(r"[;&|]", snippet[match.end():], maxsplit=1)[0].strip()
        key = command_key(script, rest, labels)
        if key:
            yield key
        elif shell or unlisted_call(script, rest, labels):
            # A script with no row still counts if it is invoked in multiple documents.
            yield script


def markdown_lines(text):
    """Prose and shell-example lines, ignoring non-shell fenced examples."""
    for language, lines in markdown_parts(text):
        if language is None or language in SHELLS:
            for line in lines:
                yield line, language is not None


def prose_spans(path, line, labels):
    """Inline code, excluding the tools' Used by column and bare row cross-references."""
    if path == "references/tools.md" and line.startswith("|"):
        cells = line.split("|")
        line = "|".join(cells[:2] + cells[3:])
    spans = INLINE.findall(line)
    if row_labels(line):
        return [code for code in spans if code not in labels]
    return spans


def uses_in(path, text, labels):
    """Uses in executable examples and inline code."""
    found = set()
    for line, shell in markdown_lines(text):
        if shell:
            found.update(commands(line, labels, shell=True))
        else:
            for code in prose_spans(path, line, labels):
                found.update(commands(code, labels))
    return found


def rows_in(text):
    return set().union(*(row_labels(line) for line, shell in markdown_lines(text) if not shell))


def by_command(document_commands):
    """Invert a mapping of documents to their command rows or uses."""
    locations = defaultdict(set)
    for path, commands in document_commands.items():
        for command in commands:
            locations[command].add(path)
    return locations


def placement_errors(documents):
    """Commands with a reference row used elsewhere, or shared commands missing their SKILL.md row."""
    rows = by_command({path: rows_in(text) for path, text in documents.items()})
    uses = by_command({path: uses_in(path, text, rows) for path, text in documents.items()})
    errors = {}
    for command in sorted(set(rows) | set(uses)):
        documents_using = rows[command] | uses[command]
        if len(documents_using) > 1 and rows[command] != {SKILL}:
            errors[command] = sorted(documents_using)
    return errors


class CommandPlacementTest(unittest.TestCase):
    def test_skill_command_rows_are_in_their_using_documents(self):
        root = Path(SKILL_DIR)
        documents = {str(p.relative_to(root)): p.read_text(encoding="utf-8") for p in root.rglob("*.md")}
        self.assertEqual(placement_errors(documents), {})

    def test_reference_row_cannot_be_used_in_a_second_document(self):
        docs = {"references/cleanup.md": "| `workers.py clean` | cleans one worker |\n"
                "```bash\npython3 \"<skill>/scripts/workers.py\" clean --root ROOT --worktree WT\n```"}
        self.assertEqual(placement_errors(docs), {})
        docs["assets/brief-template.md"] = "Run `workers.py clean --root ROOT --worktree WT`."
        self.assertEqual(placement_errors(docs), {"workers.py clean": ["assets/brief-template.md", "references/cleanup.md"]})
        docs[SKILL] = "| `workers.py clean` | cleans one worker |"
        docs["references/cleanup.md"] = docs["references/cleanup.md"].split("\n", 1)[1]
        self.assertEqual(placement_errors(docs), {})

    def test_shared_shell_commands_need_a_skill_row(self):
        docs = {"references/a.md": "```bash\npython3 scripts/check.py --root ROOT\n```",
                "references/b.md": "```sh\npython3 scripts/check.py --root ROOT\n```"}
        self.assertEqual(placement_errors(docs), {"check.py": ["references/a.md", "references/b.md"]})

    def test_mode_flags_and_cross_references(self):
        docs = {SKILL: "| `start.py` | starts a worker |\n"
                "```bash\npython3 scripts/start.py --name a --root ROOT\n```",
                "references/reopen.md": "| `start.py --replace` | replaces a worker |\n"
                "```bash\npython3 scripts/start.py --name a --replace\n```",
                "references/tools.md": "| `python3` | `start.py --replace` | workers | install |"}
        self.assertEqual(placement_errors(docs), {})
        docs[SKILL] += "\n| `wait.py` | then see `start.py --replace` |"
        self.assertEqual(placement_errors(docs), {})  # points to the row, rather than running the command
        docs[SKILL] += "\nRun `start.py --replace --name b`."
        self.assertEqual(placement_errors(docs), {"start.py --replace": [SKILL, "references/reopen.md"]})


if __name__ == "__main__":
    unittest.main()
