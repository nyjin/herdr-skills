"""Where the tested skill lives. A skill's tests sit in tests/<skill name>/ at the repository root, outside the
skill folder, so an install of the skill carries none of them."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SKILL_DIR = os.path.join(REPO, "skills", os.path.basename(HERE))


sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))
