"""Run git and leave output normalization to the caller."""
from __future__ import annotations

import subprocess
from collections.abc import Sequence


def run(args: Sequence[str], *, cwd: str | None = None, timeout: float | None = None,
        locks: bool = True, raw_status: bool = False) -> tuple[int | None, str, str]:
    command = ["git"]
    if not locks:
        command.append("--no-optional-locks")
    if cwd:
        command.extend(["-C", cwd])
    command.extend(args)
    try:
        result = subprocess.run(command, capture_output=True, text=not raw_status, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, "", str(error)
    if raw_status:
        # start captures porcelain status even when a diagnostic contains invalid UTF-8.
        return (result.returncode, result.stdout.decode("utf-8", errors="backslashreplace"),
                result.stderr.decode("utf-8", errors="backslashreplace"))
    return result.returncode, result.stdout, result.stderr
