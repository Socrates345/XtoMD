"""The laptop's view of the VPS: `xmd serve` shows the VPS's state, not this machine's (`--local` for that).

It asks over SSH (`ssh HOST`, a `~/.ssh/config` alias whose key the VPS answers with deploy/vps/status-entry.sh and
nothing else), when the page starts and on each Refresh, never on its own. A refresh that fails keeps the last
snapshot and says why: the page never shows this machine's data in its place.
"""

from __future__ import annotations

import re
import subprocess
import threading
from datetime import datetime

from .snapshot import SnapshotError, from_json
from .status import Status

DEFAULT_HOST = "xmd-vps-status"  # the ~/.ssh/config alias `xmd serve` asks when given neither --vps nor --local
HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # an alias, never something ssh could read as an option
TIMEOUT_SECONDS = 30
MAX_BYTES = 8 * 1024 * 1024  # a ~1 MB brief travels in the snapshot, JSON-escaped (non-ASCII grows to \uXXXX)


def check_host(host: str) -> str:
    if not HOST.fullmatch(host or ""):
        raise ValueError(f"not an SSH host name: {host!r} (a Host of ~/.ssh/config, such as xmd-vps-status)")
    return host


def _last_line(data: bytes) -> str:
    lines = [line.strip() for line in data.decode("utf-8", "replace").splitlines() if line.strip()]
    return lines[-1][:300] if lines else ""


class Remote:
    def __init__(self, host: str, run=subprocess.run, clock=lambda: datetime.now().astimezone()):
        self.host = check_host(host)
        self.run = run
        self.clock = clock
        self.snapshot: Status | None = None
        self.made_at: datetime | None = None  # when the VPS read its state
        self.loaded_at: datetime | None = None  # when this page received it
        self.error = ""  # why the last refresh failed ("" when it worked)
        self.ready = threading.Event()  # set once the first refresh ended, whatever its outcome
        self._lock = threading.Lock()

    def _ask(self) -> tuple[Status, datetime]:
        argv = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=10",
                "-o", "ServerAliveCountMax=2", self.host]
        try:
            done = self.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=TIMEOUT_SECONDS, check=False)
        except FileNotFoundError:
            raise SnapshotError("ssh is not installed on this machine (Windows: Settings > Optional features > "
                                "OpenSSH Client)") from None
        except subprocess.TimeoutExpired:
            raise SnapshotError(f"the VPS did not answer within {TIMEOUT_SECONDS} seconds") from None
        except OSError as exc:
            raise SnapshotError(f"ssh could not be started ({exc.strerror or exc})") from None
        why = _last_line(done.stderr or b"")
        if done.returncode == 255:
            raise SnapshotError(f"could not reach the VPS as {self.host}" + (f": {why}" if why else ""))
        if done.returncode != 0:
            raise SnapshotError(f"the VPS could not read its state (exit {done.returncode})"
                                + (f": {why}" if why else ""))
        if len(done.stdout) > MAX_BYTES:
            raise SnapshotError("the VPS sent more than a snapshot can be: nothing of it is shown")
        return from_json(done.stdout.decode("utf-8", "replace"))

    def refresh(self) -> bool:
        """Ask the VPS once (a refresh already under way is waited for, not doubled). Whether it worked."""
        if not self._lock.acquire(blocking=False):
            with self._lock:  # someone else is asking: their answer is ours
                return not self.error
        try:
            try:
                self.snapshot, self.made_at = self._ask()
            except SnapshotError as exc:
                self.error = str(exc)
                return False
            self.loaded_at = self.clock()
            self.error = ""
            return True
        finally:
            self.ready.set()
            self._lock.release()
