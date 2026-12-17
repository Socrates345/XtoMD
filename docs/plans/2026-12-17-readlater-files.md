# One undated readlater file per kind, and only briefs in `digests/`

## Context

Every run writes dated `…-feeds-readlater.md` and `…-youtube-readlater.md` files next to the briefs, and each one is
downloaded to the phone's `1_unverified`. They pile up. Wanted:

- `digests/` shows only the three briefs: feeds, YouTube and X.
- The X brief is renamed `<date>-<hour>-24h-X-brief.md`.
- `1_unverified` holds at most one `feeds-readlater.md` and one `youtube-readlater.md`, without a date.

Decided with the user:

- If the file is already there, only the links it lacks are **added at its end**; what it holds is never changed.
- `verify-downloaded-briefs` still adds the tasks to `Read later.md` and takes the file out of `1_unverified`.

## Design

The server cannot see the phone's `1_unverified`, so the merge has to happen **on the phone, at download**. The server
still needs to hand over each run's new links, so it keeps one small dated file per run in a hidden folder,
`digests/.readlater/`. The phone never shows those names: it merges them into the two undated files.

Each dated file is taken once (`~/.xmd-pulled`, as today), so a link already verified, or deleted by hand, does not
come back with the next download.

## Changes

1. **X brief name**: `scripts/assemble_brief.py` (~line 240), `{stamp}-X-brief.md`. All variants follow:
   `24h-X-brief`, `24h-keep30-X-brief`, `lastrun-X-brief`. Existing files are not renamed. The `*-brief*.md` patterns
   and `kind_of()` (`xmd/feeds/briefs.py`) already accept old and new names.

2. **Server side**
   - `xmd/feeds/briefs.py`: `readlater_path()` returns `digests/.readlater/<stamp>-<kind>-readlater.md`; the folder is
     made when needed. Task lines and the "marked as said only once written" rule do not change.
   - `deploy/brief.sh`: look for the run's new fragments in `.readlater/`.
   - `deploy/vps/ssh-entry.sh` (`pull`): also send `.readlater/*-readlater*.md` of the last N days, under their plain
     names (no folder in the archive), so an old phone script and a new server still work together, and the reverse.
     Dated fragments still at the top of `digests/` are sent too, so nothing pending is lost.

3. **The merge**: new `deploy/readlater.sh`, sourced by `termux/vps.sh` (download), `brief.sh` (brief made on the phone
   itself, `XMD_BRIEF_DEST`) and `termux/verify.sh` (shares the one definition of `task_shape`).
   - `*-feeds-readlater*.md` goes to `feeds-readlater.md`, `*-youtube-readlater*.md` to `youtube-readlater.md`.
   - Creates the file if missing; otherwise appends the tasks whose link is not in it (same link comparison as
     `verify.sh`: exact, less one trailing `/`). Adds a final newline first if the file lacks one.
   - A fragment holding any line that is not a task, or of another kind, is **not** merged: it lands under its own
     name, as today, so the gate rejects it alone instead of the whole file with its good links.
   - Never writes through a symbolic link. The name is recorded in `~/.xmd-pulled` only after the merge succeeded.

4. **Gate, `deploy/termux/verify.sh`**: two things the fixed names would otherwise break
   - Put-away name: `~/.xmd-readlater-done/feeds-readlater.md` would already exist the second time, leaving the file
     stuck in `1_unverified`. Add a timestamp to the name there.
   - Ticked tasks: the file now stays long enough to be ticked by hand, and today one `- [x]` line sends the whole file
     to quarantine. Accept `- [x]` with the same link checks, and leave it out of `Read later.md` (already read).
   - The forbidden patterns, size limit, link checks and changed-since-report checks stay as they are.

5. **Docs**: `docs/usage.md` (Three briefs, Read later, The brief, `--out`), `docs/remote.md` (diagram, Into the vault),
   `docs/remote-setup.md`, `README.md`, docstrings and script headers that give the old names, and a numbered entry in
   `docs/digest-summary.md`. Rename this plan `2026-12-17-readlater-files.md`.

Not touched: `Read later.md` itself, `readlater/`, `feeds.db`, the shortcuts, the settings page, any existing file.

## Verification

- Update the name and folder expectations in `tests/deploy/test_deploy_scripts.py`, `tests/feeds/test_feed_briefs.py`,
  `tests/feeds/test_feed_store.py`, `tests/scripts/test_assemble_brief.py` and `test_make_brief.py`.
- New tests:
  - `digests/` top level holds only `*-brief*.md` after a run.
  - Two downloads give one `feeds-readlater.md` with both runs' links, no repeats, and earlier lines byte for byte.
  - A verified link does not return on the next download; a second verify works (put-away name).
  - A ticked task passes the gate and is not added to `Read later.md`.
  - A malformed fragment stays separate and only it is rejected; a symbolic-link target is refused.
  - `pull` sends plain names, both from `.readlater/` and from the old place.
- Run `.venv/bin/python -m pytest -q` (all tests), and `bash -n` on each changed script.
- On the real setup (user): update the VPS and the phone, in either order. Tap `download-latest-daily-brief` after two
  runs, check there is one file of each kind, then tap `verify-downloaded-briefs`. Dated readlater files already in
  `1_unverified` are handled by that same tap.
