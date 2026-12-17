# Sourced by brief.sh, termux/vps.sh and termux/verify.sh: the Read later files of 1_unverified, one per kind and
# without a date (feeds-readlater.md, youtube-readlater.md). Each run writes its new links to a small dated file of
# its own (digests/.readlater/, xmd/feeds/briefs.py); on the phone they are added here to the one file of their kind.

# one Read later task, ticked or not: the title's [ and ] are escaped (\[ \]) and the link's ( ) [ ] percent-encoded,
# so the title ends at the first unescaped "](" and the link at the first ")". Groups: 1 the tick, 3 the link
task_shape='^- \[([ xX])\] \[([^]\]|\\.)+\]\((https?://[^ ()<>]+)\) — .+$'

# readlater_merge FRAGMENT FOLDER: add the tasks of FRAGMENT whose link is not there yet at the end of FOLDER's file of
# its kind, made if missing. What that file holds already (ticks, edits) is kept byte for byte.
#   0  merged; $merged_into is the file's name and $merged_count how many tasks were added
#   1  not one to merge: another kind, a line that is no task (one bad line must not cost the good links of the
#      whole file: on its own, the gate rejects it alone), or a file there that is no ordinary file
#   2  it could not be written: nothing changed
readlater_merge() {
    local fragment="$1" folder="$2" line url target staged tasks=0
    local -A known=()
    local new_tasks=()
    merged_into="" merged_count=0
    case "${fragment##*/}" in
        *-feeds-readlater*.md) merged_into=feeds-readlater.md ;;
        *-youtube-readlater*.md) merged_into=youtube-readlater.md ;;
        *) return 1 ;;
    esac
    target="$folder/$merged_into"
    if [[ -L "$target" || ( -e "$target" && ! -f "$target" ) ]]; then return 1; fi
    if [[ -e "$target" ]]; then
        [[ -r "$target" ]] || return 2
        while IFS= read -r url; do
            known["${url%/}"]=1
        done < <(grep -a -o -E 'https?://[^] ()<>[]+' -- "$target" || true)
    fi
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ -n "${line//[[:space:]]/}" ]] || continue
        [[ "$line" =~ $task_shape ]] || return 1
        tasks=$((tasks + 1))
        url="${BASH_REMATCH[3]%/}"
        [[ -z "${known["$url"]:-}" ]] || continue
        known["$url"]=1
        new_tasks+=("$line")
    done < "$fragment"
    (( tasks > 0 )) || return 1
    (( ${#new_tasks[@]} > 0 )) || return 0
    # a copy with the new lines after it, put in place by one rename: never a half-written line
    staged="$(mktemp "$folder/.readlater.XXXXXX")" || return 2
    if { [[ ! -e "$target" ]] || cat -- "$target"; } > "$staged" \
        && { [[ ! -s "$staged" || -z "$(tail -c 1 -- "$staged")" ]] || printf '\n' >> "$staged"; } \
        && printf '%s\n' "${new_tasks[@]}" >> "$staged" \
        && { chmod --reference="$([[ -e "$target" ]] && echo "$target" || echo "$fragment")" "$staged" 2> /dev/null || true; } \
        && mv -f -- "$staged" "$target"; then
        merged_count=${#new_tasks[@]}
        return 0
    fi
    rm -f -- "$staged"
    return 2
}
