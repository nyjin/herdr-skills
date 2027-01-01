"""Run git and leave output normalization to the caller."""
from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence


def _finish_on_interrupt(command, timeout, text):
    # Pipes would lose their reader on exit and Git could die on its next progress write.
    with tempfile.TemporaryFile(mode="w+" if text else "w+b") as out, tempfile.TemporaryFile(
            mode="w+" if text else "w+b") as err:
        child = subprocess.Popen(command, stdout=out, stderr=err)
        try:
            child.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            raise
        out.seek(0)
        err.seek(0)
        return subprocess.CompletedProcess(command, child.returncode, out.read(), err.read())


def run(args: Sequence[str], *, cwd: str | None = None, timeout: float | None = None,
        locks: bool = True, raw_status: bool = False, finish_on_interrupt: bool = False) -> tuple[int | None, str, str]:
    """Run Git and return its status and output. With finish_on_interrupt, let Git finish independently
    when the caller is interrupted. Killing a worktree write can leave a locked partial checkout.
    An explicit timeout still kills and reaps Git.
    """
    command = ["git"]
    if not locks:
        command.append("--no-optional-locks")
    if cwd:
        command.extend(["-C", cwd])
    command.extend(args)
    try:
        if finish_on_interrupt:
            result = _finish_on_interrupt(command, timeout, not raw_status)
        else:
            result = subprocess.run(command, capture_output=True, text=not raw_status, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, "", str(error)
    if raw_status:
        # start captures porcelain status even when a diagnostic contains invalid UTF-8.
        return (result.returncode, result.stdout.decode("utf-8", errors="backslashreplace"),
                result.stderr.decode("utf-8", errors="backslashreplace"))
    return result.returncode, result.stdout, result.stderr
