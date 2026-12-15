#!/usr/bin/env bash
# All the UI's SSH key may do on the VPS: open the settings page for the length of the connection. In
# ~xmd/.ssh/authorized_keys, on one line (a key of its own: not the one ssh-entry.sh answers):
#
#   restrict,port-forwarding,permitopen="127.0.0.1:8787",command="bash /home/xmd/XtoMD/deploy/vps/ui-entry.sh" ssh-ed25519 AAAA... pixel-ui
#
# The key can then forward the phone's port 8787 to the page and nothing else, and run nothing but this script,
# whatever it asks for. The page listens on 127.0.0.1 only, prints its one-time login link, and stops when the
# connection ends (sshd closes its input), after 30 minutes unused, or after 4 hours (xmd/web/serve.py).
set -euo pipefail

. "$(dirname "${BASH_SOURCE[0]}")/../common.sh"
if [[ -n "${SSH_ORIGINAL_COMMAND:-}" ]]; then
    echo "this key opens the settings page and does nothing else: connect without a command" >&2
    exit 2
fi
cd "$repo"
if ! "$python" -c 'import starlette, uvicorn, jinja2' 2> /dev/null; then
    echo "the settings page needs its extra: .venv/bin/pip install -e '.[ui]' (docs/remote-setup.md)" >&2
    exit 1
fi
export PYTHONUNBUFFERED=1  # the login line reaches the phone at once
exec "$python" -m xmd.cli serve --local  # this machine is the VPS: its own state, never asked over SSH
