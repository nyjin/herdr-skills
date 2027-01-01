"""Check package boundaries, including imports inside functions."""
import ast
import unittest
from pathlib import Path

from skill_paths import SKILL_DIR

PACKAGE = Path(SKILL_DIR) / "scripts" / "hpw"
ALLOWED = {
    "paths": set(), "commands": set(),
    "adapters": {"adapters"}, "state": {"state", "adapters"},
    "deliver": {"deliver", "state", "adapters"}, "hooks": {"hooks", "state", "adapters"},
    "cost": {"state", "adapters"},
    "start": {"start", "deliver", "state", "adapters"},
    "workers": {"workers", "deliver", "state", "adapters"},
}


def imports(tree, module):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            base = module[:-node.level] if node.level else ()
            if node.module:
                base = (*base, *node.module.split("."))
            for alias in node.names:
                yield ".".join((*base, alias.name))


class LayerTest(unittest.TestCase):
    def test_import_direction(self):
        self.assertTrue(PACKAGE.is_dir())
        for path in PACKAGE.rglob("*.py"):
            module = path.relative_to(PACKAGE.parent).with_suffix("").parts
            source = path.read_text()
            with self.subTest(path=path):
                self.assertNotIn("sys.path", source)
                for name in imports(ast.parse(source), module):
                    if name.startswith("hpw."):
                        target = name.split(".")[1]
                        self.assertIn(target, ALLOWED[module[1]] | {"paths", "commands"}, name)
