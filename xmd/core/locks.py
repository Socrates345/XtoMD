"""The brief's lock, `<digests>/.brief.lock`, from Python.

deploy/brief.sh holds it with flock(1) while a brief is made; flock(1) and fcntl.flock are the same flock(2) lock, so
what takes it here (a feeds fetch, a save of a subscriptions list from the web UI) and the timer's brief never run
over each other. On Windows, where neither the lock nor brief.sh exists, both helpers do nothing.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

LOCK_NAME = ".brief.lock"


class Busy(RuntimeError):
    """A brief (or another holder) has the lock."""


@contextmanager
def brief_lock(digests: Path, wait: float = 0.0) -> Iterator[None]:
    """Hold the brief's lock for the `with` block, waiting up to `wait` seconds for it; Busy if it stays taken."""
    if fcntl is None:
        yield
        return
    digests = Path(digests)
    digests.mkdir(parents=True, exist_ok=True)
    with open(digests / LOCK_NAME, "a") as handle:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise Busy("a brief is being made") from None
                time.sleep(0.2)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def is_running(digests: Path) -> bool:
    """Whether something holds the lock right now (a brief being made). Never creates the lock file."""
    path = Path(digests) / LOCK_NAME
    if fcntl is None or not path.exists():
        return False
    with open(path, "a") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
