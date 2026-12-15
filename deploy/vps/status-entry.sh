#!/usr/bin/env bash
# All the laptop's status key may do on the VPS: print what the settings page would show, as one line of JSON, and
# nothing else (the laptop's `xmd serve` reads it). In ~xmd/.ssh/authorized_keys, on one line (a key of its own):
#
#   restrict,command="bash /home/xmd/XtoMD/deploy/vps/status-entry.sh" ssh-ed25519 AAAA... laptop-status
#
# `restrict` with nothing given back: no shell, no forwarding, no files. The script only reads: xmd.db is opened
# read-only, and nothing is written (xmd/web/snapshot.py).
set -euo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
if [[ -n "${SSH_ORIGINAL_COMMAND:-}" ]]; then
    echo "this key reads the VPS's state for the laptop's page and does nothing else: connect without a command" >&2
    exit 2
fi
cd "$repo"
if ! "$python" -c 'import xmd.web.snapshot' > /dev/null 2>&1; then  # one line the laptop's page can show, not a traceback
    echo "the VPS's Python packages are missing or old: as xmd, cd ~/XtoMD && .venv/bin/pip install -e ." >&2
    exit 1
fi
exec "$python" -m xmd.web.snapshot
