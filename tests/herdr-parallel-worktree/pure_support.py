"""Load skill scripts and guard decision tests against external calls."""
import subprocess
import unittest
from unittest.mock import patch

import skill_paths  # noqa: F401
from hpw.adapters import git_cli, herdr_cli


class PureCase(unittest.TestCase):
    """Fail a decision test if it runs a program."""

    extra = ()

    def setUp(self):
        """Block the shared adapters and any feature-specific calls."""
        blocked = ((git_cli, "run"), (herdr_cli, "call"), (herdr_cli, "result"),
                   (herdr_cli, "pane_text"), (subprocess, "run"))
        for module, name in blocked + self.extra:
            patcher = patch.object(module, name, side_effect=AssertionError(f"{name} called from a decision"))
            patcher.start()
            self.addCleanup(patcher.stop)


def worker_record(name: str, **fields) -> dict:
    """One herdr pane or agent record carrying a worker launch."""
    mode = fields.pop("mode", "worktree")
    agent = fields.get("agent", "claude")
    caller = fields.pop("orchestrator_pane", "owner")
    tokens = {"hpw_name": name, "hpw_launch": f"{mode} {agent} - -", "hpw_orchestrator": caller or "-"}
    tokens.update(fields.pop("tokens", {}))
    return {"name": name, "pane_id": "wf1:p1", "agent": agent, "tokens": tokens, **fields}
