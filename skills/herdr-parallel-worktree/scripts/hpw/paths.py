"""Skill paths keep the installation symlink. Read environment overrides at call time."""
import os

SCRIPTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_DIR = os.path.dirname(SCRIPTS)


def data_dir(env=None):
    env = os.environ if env is None else env
    base = env.get("HERDR_SKILLS_DATA_HOME") or os.path.expanduser("~/.local/share/herdr-skills")
    return os.path.join(base, "herdr-parallel-worktree")


def temp_dir():
    base = os.environ.get("TMPDIR")
    return os.path.join(base, "herdr-pw") if base else f"/tmp/herdr-pw-{os.getuid()}"
