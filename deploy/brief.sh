#!/usr/bin/env bash
# One brief, start to finish, on a machine that is not the laptop: the VPS (its timer, or the phone over SSH) or
# the phone itself (Termux). Run it as `bash deploy/brief.sh ...`: neither the executable bit nor the line above
# is relied on, a Windows checkout keeps neither.
#
#   bash deploy/brief.sh 24h        everything published in the last 24 hours
#   bash deploy/brief.sh since      only what is new since the last brief this machine made
#   bash deploy/brief.sh 24h 30     the same, cut to 30% of the whole day (about what a 10-minute brief was)
#
# The settings (which model server, the keys, where to copy the brief, which topic to notify) come from .env at the
# repo root, never from the command line: deploy/env.example lists them, docs/remote.md explains them.
set -euo pipefail

usage() {
    echo "usage: brief.sh 24h|since [PERCENT]" >&2
    exit 2
}

[[ $# -ge 1 && $# -le 2 ]] || usage
case "$1" in
    24h) window=--24h ;;
    since) window=--since-last-run ;;
    *) usage ;;
esac
keep=""  # the share of the whole day to keep: 1 to 100, "30" or "30%"
if [[ $# -eq 2 ]]; then
    keep="${2%\%}"
    [[ "$keep" =~ ^[0-9]{1,3}$ && 10#$keep -ge 1 && 10#$keep -le 100 ]] || usage
    keep=$((10#$keep))
fi

. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
. "$repo/deploy/readlater.sh"
cd "$repo"
if [[ ! -x "$python" ]]; then
    echo "no $python: make the virtual environment first (docs/remote-setup.md)" >&2
    exit 1
fi
if [[ -f .env ]]; then
    set -a
    . ./.env
    set +a
fi
export PYTHONUNBUFFERED=1  # progress line by line over SSH and in the journal, not in one block at the end

digests="$(digests_dir)"
mkdir -p "$digests"

# one brief at a time: the timer and a run asked for from the phone must not share a fetch, a digest and its cursor.
# A few seconds of patience: the web UI holds the same lock for the instant it saves a subscriptions list, and the
# timer's run must not be skipped for that (exit 75 counts as success, so a skipped brief would go unnoticed)
lock_wait="${XMD_LOCK_WAIT:-10}"
[[ "$lock_wait" =~ ^[0-9]{1,3}$ ]] || lock_wait=10
exec 9> "$digests/.brief.lock"
if ! flock -w "$lock_wait" 9; then
    echo "a brief is already being made on this machine: try again in a few minutes" >&2
    exit 75
fi

shopt -s nullglob
declare -A before=()  # the briefs (and Read later fragments) already there: a brief never replaces another, so
for brief in "$digests"/*-brief*.md "$digests"/.readlater/*-readlater*.md; do  # what is new is this run's
    before["$brief"]=1
done

args=("$window" --wait 0)  # nobody is there to start a server that is down: fail now, not in 15 minutes
if [[ -n "$keep" ]]; then
    args+=(--keep "$keep")
fi
code=0
"$python" scripts/make_brief.py "${args[@]}" || code=$?
new=()  # the briefs this run wrote: none when there was nothing new, or the run failed before its brief
for brief in "$digests"/*-brief*.md; do
    [[ -n "${before[$brief]:-}" ]] || new+=("$brief")
done
fragments=()  # the Read later fragments it wrote for them (xmd/feeds/briefs.py: only when a feed had news)
for fragment in "$digests"/.readlater/*-readlater*.md; do
    [[ -n "${before[$fragment]:-}" ]] || fragments+=("$fragment")
done

# the phone on its own: put the brief where the Files app, or the vault, can see it
if [[ -n "${XMD_BRIEF_DEST:-}" ]]; then
    mkdir -p "$XMD_BRIEF_DEST"
    for brief in "${new[@]}"; do
        cp "$brief" "$XMD_BRIEF_DEST/"
        echo "copied $(basename "$brief") to $XMD_BRIEF_DEST"
    done
    for fragment in "${fragments[@]}"; do  # to the one file of their kind there
        if readlater_merge "$fragment" "$XMD_BRIEF_DEST"; then
            echo "added $merged_count link(s) to $merged_into in $XMD_BRIEF_DEST"
        else
            cp "$fragment" "$XMD_BRIEF_DEST/"
            echo "copied $(basename "$fragment") to $XMD_BRIEF_DEST"
        fi
    done
fi

# tell the phone, on the ntfy topic XMD_NOTIFY_URL names (docs/remote.md). The server in between reads the text, so
# it is file names and an exit code, never what a brief says. A notification that fails fails nothing else.
notify() {  # notify TITLE TAG MESSAGE
    [[ -n "${XMD_NOTIFY_URL:-}" ]] || return 0
    # the URL on stdin, not the command line: the topic's name is its password, and any user can read a command line
    curl --silent --show-error --fail --max-time 15 --retry 2 --config - -H "Title: $1" -H "Tags: $2" \
        --data-raw "$3" <<< "url = \"$XMD_NOTIFY_URL\"" > /dev/null \
        || echo "the notification could not be sent (XMD_NOTIFY_URL in .env)" >&2
}
names="$(printf '%s\n' "${new[@]##*/}")"
# and how many feed posts and videos, counts only: the feeds and YouTube briefs' headings say how many are new, a
# fragment has a task a line
count() {  # the number after the first "## <heading> — " in the new briefs
    local brief n total=0
    for brief in "${new[@]}"; do
        n="$(grep -m 1 -o -E "^## $1 — [0-9]+" -- "$brief" | grep -o -E '[0-9]+$' || true)"
        total=$((total + ${n:-0}))
    done
    echo "$total"
}
to_read="$(count '📰 New to read')"
to_watch="$(count '📺 New to watch')"
queued=0
for fragment in "${fragments[@]}"; do
    queued=$((queued + $(grep -c -E '^- \[ \] ' -- "$fragment" || true)))
done
said=()
[[ "$to_read" -gt 0 ]] && said+=("📰 $to_read new to read")
[[ "$to_watch" -gt 0 ]] && said+=("📺 $to_watch new to watch")
if [[ ${#said[@]} -gt 0 ]]; then
    line="${said[0]}"
    for part in "${said[@]:1}" "$queued for Read later"; do
        line+=" · $part"
    done
    names+=$'\n'"$line"
fi
if [[ ${#new[@]} -gt 0 && "$code" -eq 0 ]]; then
    notify "XtoMD: brief ready" newspaper "$names"
elif [[ ${#new[@]} -gt 0 ]]; then  # chunks failed: their posts are one-liners under "Not summarized"
    notify "XtoMD: brief ready, some posts not summarized" newspaper "$names"
elif [[ "$code" -ne 0 ]]; then  # nothing new in the window (exit 0) is not worth a notification
    notify "XtoMD: no brief, the run failed" warning \
        "exit $code: what the run printed says why (the daily run's: journalctl -u xmd-brief.service -e)"
fi

# a rented disk need not keep what has been read: the briefs and digests (not the database, the exports or the runs:
# `xmd fetch` prunes those itself, see KEEP_DAYS in xmd/core/store.py and EXPORT_KEEP_DAYS in xmd/cli.py)
if [[ "${XMD_KEEP_DAYS:-}" =~ ^[0-9]+$ ]]; then
    find "$digests" -maxdepth 1 -type f -name '*.md' -mtime +"$XMD_KEEP_DAYS" -delete
    if [[ -d "$digests/.readlater" ]]; then
        find "$digests/.readlater" -maxdepth 1 -type f -name '*-readlater*.md' -mtime +"$XMD_KEEP_DAYS" -delete
    fi
fi

exit "$code"
