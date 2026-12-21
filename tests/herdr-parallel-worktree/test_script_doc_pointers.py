"""Script and hook messages must point to existing skill files and headings."""
import re
import unittest
from pathlib import Path

from skill_paths import SKILL_DIR

# File alone, numbered step/section (possibly a range), or a quoted heading.
POINTER = re.compile(
    r'(?P<file>SKILL\.md|(?:references|assets)/[\w.-]+\.(?:md|json))'
    r'(?: (?:steps?|sections?) (?P<first>\d+)(?:-(?P<last>\d+))?|, "(?P<heading>[^"]+)")?'
)


class ScriptDocPointersTest(unittest.TestCase):
    def test_script_doc_pointers_resolve(self):
        skill = Path(SKILL_DIR)
        for script in (skill / "scripts").rglob("*.py"):
            for pointer in POINTER.finditer(script.read_text(encoding="utf-8")):
                with self.subTest(script=script.name, pointer=pointer.group()):
                    doc = skill / pointer["file"]
                    self.assertTrue(doc.is_file(), f"missing {doc}")
                    self.assert_heading(doc, pointer)

    def assert_heading(self, doc, pointer):
        text = doc.read_text(encoding="utf-8")
        headings = re.findall(r"^#{1,6} (.+)$", text, re.MULTILINE)
        if pointer["heading"]:
            self.assertIn(pointer["heading"], headings)
        if pointer["first"]:
            first = int(pointer["first"])
            last = int(pointer["last"] or first)
            steps = set(map(int, re.findall(r"^#{1,6} (\d+)\. ", text, re.MULTILINE)))
            self.assertLessEqual(set(range(first, last + 1)), steps)


if __name__ == "__main__":
    unittest.main()
