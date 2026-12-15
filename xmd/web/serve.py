"""`xmd serve`: the page on 127.0.0.1, for as long as someone is there to use it.

It prints one line, `XMD-UI-LOGIN http://127.0.0.1:PORT/login?token=...`, the one-time link to open (deploy/termux/
ui.sh opens it on the phone). It stops by itself on the first of:
- its standard input closing: over SSH, the phone went away (sshd does not stop a forced command when the client
  disconnects, but it does close the command's input);
- its parent process going away;
- 30 minutes without a request, or 4 hours in all.
"""

from __future__ import annotations

import os
import socket
import sys
import threading
import time

from .security import Sessions

PORT = 8787
IDLE_SECONDS = 30 * 60
MAX_SECONDS = 4 * 60 * 60
POLL_SECONDS = 5.0


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def watch(server, sessions: Sessions, *, parent: int, started: float, clock=time.monotonic, sleep=time.sleep,
          getppid=os.getppid, idle: float = IDLE_SECONDS, most: float = MAX_SECONDS) -> str:
    """Wait until the server should stop, tell it to, and say why."""
    while not server.should_exit:
        now = clock()
        why = ("its parent went away" if getppid() != parent else
               "4 hours open" if now - started > most else
               "30 minutes unused" if now - sessions.last_seen > idle else "")
        if why:
            server.should_exit = True
            return why
        sleep(POLL_SECONDS)
    return "stopped"


def _stdin_closed(server, reasons: list[str]) -> None:
    try:
        while sys.stdin.buffer.read(4096):
            pass
    except (OSError, ValueError):
        pass
    if not server.should_exit:
        reasons.append("the session ended")
        server.should_exit = True


def serve(config: str, port: int = PORT, vps: str = "") -> int:
    """With `vps` (an SSH host alias), the page shows that server's state, read-only (xmd/web/remote.py)."""
    try:
        import uvicorn

        from .app import make_app
        from .remote import Remote
    except ImportError as exc:
        print(f"the web UI needs its extra: .venv/bin/pip install -e '.[ui]' ({exc.name} is missing)", file=sys.stderr)
        return 1
    if not port_free(port):
        print(f"the UI is already open in another session (port {port} is taken): close that one first",
              file=sys.stderr)
        return 75
    try:
        remote = Remote(vps) if vps else None
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if remote:  # asked now, so that the page is usually ready by the time the link is opened
        threading.Thread(target=remote.refresh, daemon=True).start()
        print(f"the page shows the VPS's state ({vps}), read-only: it asks again on each Refresh", flush=True)
    sessions = Sessions()
    server = uvicorn.Server(uvicorn.Config(
        make_app(config, sessions, port, remote=remote), host="127.0.0.1", port=port, access_log=False, server_header=False,
        date_header=False, log_level="warning", lifespan="off", proxy_headers=False,
    ))
    print(f"XMD-UI-LOGIN http://127.0.0.1:{port}/login?token={sessions.token}", flush=True)
    print("the link works once, within 10 minutes. The UI stops when this session ends, after 30 minutes unused, "
          "or after 4 hours.", flush=True)
    reasons: list[str] = []
    threading.Thread(target=_stdin_closed, args=(server, reasons), daemon=True).start()
    threading.Thread(target=lambda: reasons.append(watch(server, sessions, parent=os.getppid(),
                                                         started=time.monotonic())), daemon=True).start()
    server.run()
    print(f"UI stopped ({reasons[0] if reasons else 'stopped'})", flush=True)
    return 0
