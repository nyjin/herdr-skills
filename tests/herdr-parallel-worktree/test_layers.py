"""Check package boundaries, including imports inside functions."""
import ast
import os
import subprocess
import unittest
from pathlib import Path

from skill_paths import SCRIPT, SKILL_DIR

SCRIPTS = Path(SKILL_DIR) / "scripts"
PACKAGE = SCRIPTS / "hpw"
SHARED = {"paths", "commands"}
ALLOWED = {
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
    def test_commands_start_with_safe_path(self):
        env = dict(os.environ, PYTHONSAFEPATH="1", PYTHONPATH="")
        env.pop("HERDR_PW_WORKER", None)
        for script in sorted(SCRIPTS.glob("*.py")):
            with self.subTest(script=script.name):
                result = subprocess.run([*SCRIPT, script, "--help"], cwd=SCRIPTS.parent.parent,
                                        env=env, text=True, capture_output=True, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_import_direction(self):
        self.assertTrue(PACKAGE.is_dir())
        scripts = {path.stem for folder in (SCRIPTS, SCRIPTS / "hooks") for path in folder.glob("*.py")}
        for path in PACKAGE.rglob("*.py"):
            module = path.relative_to(PACKAGE.parent).with_suffix("").parts
            source = path.read_text()
            with self.subTest(path=path):
                self.assertNotIn("sys.path", source)
                layer = module[1]
                allowed = set() if layer in SHARED else ALLOWED.get(layer, set()) | SHARED
                for name in imports(ast.parse(source), module):
                    self.assertNotIn(name.split(".")[0], scripts, name)
                    if name.startswith("hpw."):
                        target = name.split(".")[1]
                        self.assertIn(target, allowed, name)
