"""Coordinate prompt steps and wait polls across processes."""
import contextlib
import fcntl
import os

from hpw import paths


@contextlib.contextmanager
def turn(name, *, step=False):
    """Reserve a step's replies before sending. A regular poll skips a reserved worker.

    The lock carries no data. A crash releases it, including for agents started outside the registry.
    """
    os.makedirs(paths.temp_dir(), exist_ok=True)
    path = os.path.join(paths.temp_dir(), f"turn-{os.path.basename(name)}.lock")
    with open(path, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if step else fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
