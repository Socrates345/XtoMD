#!/data/data/com.termux/files/usr/bin/bash
# On the phone (Termux): open the settings page of the VPS. The `open-settings-ui` button runs this.
#
#   bash deploy/termux/ui.sh
#
# It connects with the UI's own key (Host xmd-vps-ui in ~/.ssh/config, docs/remote-setup.md), forwards the phone's
# port 8787 to the page, and opens the one-time login link the page prints, in the browser. The page stays open while
# this session does: close the session (or Ctrl+C) and it stops on the VPS.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ -f "$repo/.env" ]]; then
    set -a
    . "$repo/.env"
    set +a
fi
host="${XMD_VPS_UI_HOST:-xmd-vps-ui}"
# the only line opened: the page's own login link, on the forwarded port, with a token and nothing else
login='^XMD-UI-LOGIN (http://127\.0\.0\.1:8787/login\?token=[A-Za-z0-9_-]{43})$'

termux-wake-lock 2> /dev/null || true  # the tunnel must survive the screen going off
trap 'termux-wake-unlock 2> /dev/null || true' EXIT

echo "connecting to the settings page ..."
ssh -T -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=4 \
    -L 8787:127.0.0.1:8787 "$host" | while IFS= read -r line; do
    if [[ "$line" =~ $login ]]; then
        echo "opening the page in the browser (keep this session open while you use it)"
        termux-open-url "${BASH_REMATCH[1]}" 2> /dev/null \
            || echo "open this in the browser: ${BASH_REMATCH[1]}"
    else
        printf '%s\n' "$line"
    fi
done
