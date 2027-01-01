"""Coordinate prompt steps and wait polls across processes."""
import contextlib
import fcntl
import os


def lock_path(kind: str, name: str) -> str:
    folder = os.environ.get("TMPDIR") or "/tmp"
    return os.path.join(folder, f"herdr-pw-{os.getuid()}-{kind}-{os.path.basename(name)}.lock")


@contextlib.contextmanager
def turn(name, *, step=False):
    """Reserve a step's replies before sending. A regular poll skips a reserved worker.

    The lock carries no data. A crash releases it, including for agents started outside the skill.
    """
    with opened("turn", name) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if step else fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


class LockError(Exception):
    """The caller cannot coordinate with another process."""


def opened(kind, name):
    path = lock_path(kind, name)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return open(path, "a")
    except OSError as exc:
        raise LockError(f"cannot open {path}: {exc}") from exc


@contextlib.contextmanager
def cursor(pane: str):
    """Serialize the read and conditional write of one pane's cursor."""
    with opened("cursor", pane.replace(":", "_")) as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield
