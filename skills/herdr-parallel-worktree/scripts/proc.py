"""Run shell steps or programs and leave diagnostics to the caller."""
from __future__ import annotations

import subprocess


def run(command: str | list[str], *, cwd=None, env=None, timeout=None) -> tuple[int | None, str, str]:
    """Return exit code, stdout and stderr, or None, empty stdout and the launch or timeout error."""
    if isinstance(command, str):
        command = ["sh", "-c", command]
    try:
        result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, "", str(error)
    return result.returncode, result.stdout, result.stderr
