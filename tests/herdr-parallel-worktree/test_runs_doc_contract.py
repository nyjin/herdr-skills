"""The cleanup procedure reads fields supplied by the scan and documented in workers.py --help."""
import os
import re
import unittest

import runs_fixture
from doc_test_support import REFS, help_text, read

CLEANUP = os.path.join(REFS, "cleanup.md")


def scan_help_fields(text):
    block = text.split("Each entry has:", 1)[1].split("Work state describes integration", 1)[0]
    subfields = {name: set(fields.split(", ")) for name, fields in re.findall(r"([a-z_]+): \{([^}]+)\}", block)}
    flat = re.sub(r"\([^)]*\)|\{[^}]*\}|, or null if git cannot tell", "", block)
    fields = set(re.findall(r"(?:^|[,;])\s*([a-z_]+)\b", flat))
    return fields, subfields


class RunsDocContractTest(runs_fixture.RunsCase):
    def test_cleanup_reads_only_keys_the_scan_prints_and_help_names_them(self):
        text = read(CLEANUP)
        self.worker("t", placement="tab")
        self.worker("w")
        out = self.scan()
        fields, subfields = scan_help_fields(help_text(runs_fixture.RUNS_PY))
        for worker in out["workers"]:
            self.assertEqual(fields, set(worker))
            self.assertEqual(subfields["work"], set(worker["work"]))
            self.assertEqual(subfields["ignored"], set(worker["ignored"]))
        for field in ("work", "ignored"):
            used = re.findall(rf"`{field}\.([a-z_]+)`", text)
            self.assertLessEqual(set(used), subfields[field])
        used = set(re.findall(r"`([a-z_]+)`", text))
        self.assertLessEqual({"workers", "open_elsewhere", "untracked_worktrees"}, set(out) & used)
        self.assertIn("its fields: `workers.py --help`", text)


if __name__ == "__main__":
    unittest.main()
