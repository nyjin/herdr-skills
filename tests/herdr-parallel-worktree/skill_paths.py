"""Where the tested skill lives. A skill's tests sit in tests/<skill name>/ at the repository root, outside the
skill folder, so an install of the skill carries none of them."""
import os
import shutil
import subprocess
import sys
from functools import cache

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SKILL_DIR = os.path.join(REPO, "skills", os.path.basename(HERE))


sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

# Resolve uv before a test limits PATH to its fake tools.
UV = shutil.which("uv") or "uv"
SCRIPT = [UV, "run", "--quiet", "--script"]
HOOK = [UV, "run", "--quiet", "--offline", "--script"]
DECLARE = [UV, "run", "--quiet", "--offline", "--no-cache", "--script"]


@cache
def python_dir():
    """Keep uv's installed interpreters visible when a fixture replaces HOME."""
    return subprocess.check_output([UV, "python", "dir"], text=True).strip()
