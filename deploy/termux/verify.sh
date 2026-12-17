#!/data/data/com.termux/files/usr/bin/bash
# On the phone (Termux): the gate between the briefs downloaded into the vault's 1_unverified and its 2_verified.
# The same checks as promote.ps1 on the laptop (isolated-workspace, "Obsidian vault bind-mounting"), for briefs
# the laptop never sees: on the phone, 1_unverified is excluded from Obsidian Sync, 2_verified is synced.
#
#   bash deploy/termux/verify.sh        scan 1_unverified, report, and on Enter move what was scanned
#
# Every file in 1_unverified is scanned: a .md file of at most 5 MB without any of the patterns below is clean,
# anything else is rejected. The report lists both, with the line and the pattern of every match. After Enter,
# clean files move to 2_verified and rejected ones to the quarantine folder, under the same relative path; a file
# whose name is taken there, or that changed since the report, stays in 1_unverified. Nothing is ever overwritten.
# A symbolic link anywhere in 1_unverified stops it before anything is scanned or moved.
#
# The Read later files (feeds-readlater.md and youtube-readlater.md, which vps.sh pull adds new links to; any
# `*-readlater*.md` at the top of 1_unverified) are scanned the same way, and each of their lines must also be one
# Read later task, `- [x]` once ticked:
#   - [ ] [Title](https://...) — Source · 2026-12-09
# A clean one is not moved to 2_verified: after Enter, its unticked tasks whose link is not in Read later.md yet are
# added at the end of that note (XMD_READLATER_FILE, default 2_verified/Read later.md), and the file moves to
# ~/.xmd-readlater-done (neither scanned nor synced), the time added to its name. Nothing already in the note is ever changed: the note is
# copied byte for byte with the new lines after it, and the copy replaces it in one rename, only if the note is
# still what the report saw. A fragment with any other line goes to quarantine like any rejected file.
#
# The three folders come from .env at the repo root (deploy/termux/env.example): XMD_BRIEF_DEST (1_unverified,
# where vps.sh pull puts the briefs), XMD_BRIEF_VERIFIED (2_verified) and XMD_BRIEF_REJECTED (the quarantine).
# 2_verified is never created here: it is part of the vault, and its absence means a setting is wrong.
#
# Exit codes: 0 done (or nothing to do, or no Enter: nothing moved), 1 a setting or folder is wrong, or a link
# was found.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ -f "$repo/.env" ]]; then
    set -a
    . "$repo/.env"
    set +a
fi

MAX_BYTES=$((5 * 1024 * 1024))
# case-insensitive LITERAL substrings, as in promote.ps1: several hold regex characters ("$="), so they are only
# ever given to grep -F
PATTERNS=('<%' 'dataviewjs' '$=' '<script' '<iframe' '<object' '<embed' 'javascript:' 'obsidian://' 'file:///')

for setting in XMD_BRIEF_DEST XMD_BRIEF_VERIFIED XMD_BRIEF_REJECTED; do
    if [[ -z "${!setting:-}" ]]; then
        echo "ERROR: $setting is not set: name the folder in $repo/.env (deploy/termux/env.example)"
        exit 1
    fi
done
unverified="${XMD_BRIEF_DEST%/}"
verified="${XMD_BRIEF_VERIFIED%/}"
rejected="${XMD_BRIEF_REJECTED%/}"
note="${XMD_READLATER_FILE:-$verified/Read later.md}"
done_dir="$HOME/.xmd-readlater-done"
. "$repo/deploy/readlater.sh"  # task_shape: what one Read later task looks like

if [[ -L "$unverified" ]]; then
    echo "ABORT: 1_unverified itself is a symbolic link: $unverified"
    exit 1
fi
if [[ ! -d "$unverified" ]]; then
    echo "ERROR: 1_unverified does not exist: $unverified"
    exit 1
fi
if [[ ! -d "$verified" ]]; then
    echo "ERROR: 2_verified does not exist: $verified"
    echo "This script will not create vault folders: check XMD_BRIEF_VERIFIED in .env, or let Obsidian Sync bring it."
    exit 1
fi
if [[ -L "$note" ]]; then
    echo "ABORT: Read later.md is a symbolic link: $note"
    exit 1
fi
odd="$(find "$unverified" -mindepth 1 ! -type f ! -type d -print -quit)"  # a link, a pipe, a device...
if [[ -n "$odd" ]]; then
    echo "ABORT: not a file or a folder (a symbolic link?): $odd"
    echo "Refusing to scan or move anything until this is investigated and removed."
    exit 1
fi

# --- scan: cheapest checks first, the content only of a .md file small enough
files=() status=() reasons=() sums=() details=() kinds=()
while IFS= read -r -d '' file; do
    rel="${file#"$unverified"/}"
    name="${file##*/}"
    reason="" detail=""
    if [[ "${name,,}" != *.md ]]; then
        reason="not a .md file"
    elif (( $(stat -c %s -- "$file") > MAX_BYTES )); then
        reason="size $(stat -c %s -- "$file") bytes exceeds the 5 MB limit"
    elif [[ ! -r "$file" ]]; then
        reason="cannot be read"
    else
        count=0
        for pattern in "${PATTERNS[@]}"; do
            while IFS= read -r match; do
                [[ -n "$match" ]] || continue
                count=$((count + 1))
                detail+="         line ${match%%:*}: pattern '$pattern' -> ${match#*:}"$'\n'
            done < <(grep -a -F -i -n -e "$pattern" -- "$file" || true)
        done
        if (( count > 0 )); then
            reason="$count forbidden-pattern match(es)"
        fi
    fi
    kind=file
    if [[ "$rel" != */* && "$name" == *-readlater*.md ]]; then
        kind=fragment
        if [[ -z "$reason" ]]; then
            n=0 tasks=0
            while IFS= read -r line || [[ -n "$line" ]]; do
                n=$((n + 1))
                [[ -n "${line//[[:space:]]/}" ]] || continue
                if [[ "$line" =~ $task_shape ]]; then
                    tasks=$((tasks + 1))
                else
                    reason="line $n is not a Read later task"
                    break
                fi
            done < "$file"
            [[ -n "$reason" || "$tasks" -gt 0 ]] || reason="no Read later task in it"
        fi
    fi
    kinds+=("$kind")
    files+=("$rel")
    status+=("$([[ -z "$reason" ]] && echo clean || echo rejected)")
    reasons+=("$reason")
    details+=("$detail")
    sums+=("$(sha256sum -- "$file" | cut -d' ' -f1)")
done < <(find "$unverified" -type f -print0 | sort -z)

echo
echo "=== Scan report: ${#files[@]} file(s) in 1_unverified ==="
if (( ${#files[@]} == 0 )); then
    echo "nothing to verify"
    exit 0
fi
clean=0
for i in "${!files[@]}"; do [[ "${status[$i]}" == clean ]] && clean=$((clean + 1)); done
echo
echo "-- Clean ($clean) --"
for i in "${!files[@]}"; do
    if [[ "${status[$i]}" == clean ]]; then
        echo "  OK   ${files[$i]}$([[ "${kinds[$i]}" == fragment ]] && echo "  (for Read later.md)")"
    fi
done
echo
echo "-- Rejected ($(( ${#files[@]} - clean ))) --"
for i in "${!files[@]}"; do
    if [[ "${status[$i]}" == rejected ]]; then
        echo "  FAIL ${files[$i]} - ${reasons[$i]}"
        printf '%s' "${details[$i]}"
    fi
done
echo
note_sum=absent  # what Read later.md is now: it is only ever written if it is still that after Enter
[[ -e "$note" ]] && note_sum="$(sha256sum -- "$note" | cut -d' ' -f1)"

# --- move, once asked: a deliberate step, as promote.ps1's -Fix
if ! read -r -p "Press Enter to move the clean files to 2_verified (Read later tasks: to Read later.md) and the rejected ones to quarantine (Ctrl+C: nothing moves) "; then
    echo
    echo "nothing moved"
    exit 0
fi

moved_clean=0 moved_rejected=0 attention=() fragments=()
for i in "${!files[@]}"; do
    rel="${files[$i]}"
    source="$unverified/$rel"
    if [[ "${status[$i]}" == clean && "${kinds[$i]}" == fragment ]]; then
        fragments+=("$i")  # after the other files: they go to Read later.md
        continue
    fi
    if [[ "${status[$i]}" == clean ]]; then root="$verified"; else root="$rejected"; fi
    target="$root/$rel"
    if [[ ! -f "$source" || -L "$source" ]] || [[ "$(sha256sum -- "$source" | cut -d' ' -f1)" != "${sums[$i]}" ]]; then
        attention+=("$rel  [changed or gone since the report]")
    elif [[ -e "$target" || -L "$target" ]]; then
        attention+=("$rel  [name already exists at destination]")
    elif mkdir -p -- "$(dirname -- "$target")" && mv -n -- "$source" "$target" && [[ ! -e "$source" ]]; then
        if [[ "${status[$i]}" == clean ]]; then moved_clean=$((moved_clean + 1)); else moved_rejected=$((moved_rejected + 1)); fi
    else
        attention+=("$rel  [move failed]")
    fi
done

# --- the Read later fragments: their new tasks at the end of Read later.md
sum_of() { if [[ -e "$1" ]]; then sha256sum -- "$1" | cut -d' ' -f1; else echo absent; fi; }
added=0 taken=()
if (( ${#fragments[@]} > 0 )); then
    if [[ -L "$note" || "$(sum_of "$note")" != "$note_sum" ]]; then
        for i in "${fragments[@]}"; do attention+=("${files[$i]}  [Read later.md changed since the report]"); done
        fragments=()
    elif [[ ! -d "$(dirname -- "$note")" ]]; then
        for i in "${fragments[@]}"; do attention+=("${files[$i]}  [no folder for Read later.md: $(dirname -- "$note")]"); done
        fragments=()
    fi
fi
if (( ${#fragments[@]} > 0 )); then
    declare -A known=()  # every link already in the note, exactly, less one trailing "/"
    if [[ -e "$note" ]]; then
        while IFS= read -r url; do
            known["${url%/}"]=1
        done < <(grep -a -o -E 'https?://[^] ()<>[]+' -- "$note" || true)
    fi
    new_lines=()
    for i in "${fragments[@]}"; do
        source="$unverified/${files[$i]}"
        if [[ ! -f "$source" || -L "$source" ]] || [[ "$(sha256sum -- "$source" | cut -d' ' -f1)" != "${sums[$i]}" ]]; then
            attention+=("${files[$i]}  [changed or gone since the report]")
            continue
        fi
        while IFS= read -r line || [[ -n "$line" ]]; do
            [[ "$line" =~ $task_shape ]] || continue
            [[ "${BASH_REMATCH[1]}" == " " ]] || continue  # ticked already: read
            url="${BASH_REMATCH[3]}"
            [[ -z "${known["${url%/}"]:-}" ]] || continue
            known["${url%/}"]=1
            new_lines+=("$line")
        done < "$source"
        taken+=("$i")
    done
    if (( ${#new_lines[@]} > 0 )); then
        staged="$(mktemp "$(dirname -- "$note")/.read-later.XXXXXX")"
        if [[ -e "$note" ]]; then
            cat -- "$note" > "$staged"
            [[ ! -s "$staged" || "$(tail -c 1 -- "$staged" | od -An -c | tr -d ' ')" == '\n' ]] || printf '\n' >> "$staged"
            chmod --reference="$note" "$staged" 2> /dev/null || true
        else
            printf '# Read later\n\n' > "$staged"
        fi
        printf '%s\n' "${new_lines[@]}" >> "$staged"
        if [[ ! -L "$note" && "$(sum_of "$note")" == "$note_sum" ]] && mv -f -- "$staged" "$note"; then
            added=${#new_lines[@]}
        else
            rm -f -- "$staged"
            for i in "${taken[@]}"; do attention+=("${files[$i]}  [Read later.md changed while it was written]"); done
            taken=()
        fi
    fi
    stamp="$(date +%Y-%m-%d-%H%M%S)"
    for i in "${taken[@]}"; do  # done with: kept out of the way, never deleted; the same name comes back next time
        rel="${files[$i]}"
        put="$done_dir/${rel%.md}-$stamp.md"
        mkdir -p -- "$done_dir"
        if [[ -e "$put" ]] || ! mv -n -- "$unverified/$rel" "$put" || [[ -e "$unverified/$rel" ]]; then
            attention+=("$rel  [added to Read later.md, but could not be moved to $done_dir]")
        fi
    done
fi

echo
echo "=== Summary ==="
echo "  Moved to 2_verified:   $moved_clean"
echo "  Moved to quarantine:   $moved_rejected"
if (( ${#fragments[@]} > 0 )); then
    echo "  Added to Read later:   $added task(s), from ${#taken[@]} fragment(s)"
fi
echo "  Left in 1_unverified:  ${#attention[@]}"
if (( ${#attention[@]} > 0 )); then
    echo
    echo "  NEEDS MANUAL ATTENTION (left behind in 1_unverified):"
    for line in "${attention[@]}"; do echo "    - $line"; done
fi
exit 0
