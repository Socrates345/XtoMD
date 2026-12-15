# Laptop `xmd serve` shows the VPS's state (read-only)

Date: 2026-12-15 · Placeholders only (`<vps>`, `VPS_ADDRESS`). Suggested name to keep: `2026-12-15-serve-vps-snapshot.md`.

## Context

`xmd serve` on the laptop reads the laptop's `xmd.db`, `feeds.db`, `digests/` and `systemctl`. About 95% of briefs are made on the VPS, so the laptop page shows the wrong last X fetch, wrong problems, wrong following count, wrong feeds state, and "no timer on this machine" for the next brief. The phone already sees the right data (it tunnels to `xmd serve` running on the VPS, `deploy/vps/ui-entry.sh`), but the laptop has no such path.

Decided with the user:
- The laptop's `xmd serve` talks to the VPS **in the background over SSH**, and loads VPS data **only when the page opens and on a new Refresh button**.
- A **new restricted SSH key** for this, can do one thing only.
- **Read-only first.** Actions (add/remove, Run now, Fetch feeds) are hidden and refused in VPS mode. Writing to the VPS is a later decision, once this works and is reviewed for security.
- **VPS unreachable:** keep the last good snapshot with its time, plus a red line saying why the refresh failed. Never mix in laptop data.
- **Local mode stays,** with a banner when the machine has no brief timer, pointing at VPS mode.

## Approach

### 1. Snapshot = `Status` as JSON (`xmd/web/snapshot.py`, new)
- `to_json(status) -> str` and `from_json(text) -> Status`, reusing the `Status`/`FeedState` dataclasses in `xmd/web/status.py`, `Listing`/`Line` in `xmd/web/sources_edit.py`, and `FetchReport.to_json/from_json` in `xmd/core/models.py`.
- Contents: `x_fetched_at`, `x_report`, x list and feed list (`text`, `newline`, `bom`, `sha`; `path` is set to a dummy `x.md`/`rss.md` on the laptop), feed states, newest brief (name/at/size), `next_run`, `running`, `keys` (booleans only, as today), plus `version: 1` and `made_at`.
- `from_json` is strict: version check, type check of every field, string length caps; anything off → `SnapshotError("the VPS sent something unreadable")`. Rendering already autoescapes (jinja `select_autoescape`).
- `python -m xmd.web.snapshot [--config PATH]`: prints `to_json(read_status(config))`. Imports nothing from the `ui` extra (`status.py` does not import starlette), so the VPS needs no new dependency for this.

### 2. VPS side: forced command (`deploy/vps/status-entry.sh`, new)
- Same pattern as `deploy/vps/ui-entry.sh`: sources `deploy/common.sh`, refuses any `SSH_ORIGINAL_COMMAND`, `cd "$repo"`, `exec "$python" -m xmd.web.snapshot`.
- `authorized_keys` line, as `xmd`:
  `restrict,command="bash /home/xmd/XtoMD/deploy/vps/status-entry.sh" ssh-ed25519 AAAA... laptop-status`
  `restrict` with no `port-forwarding`: no tunnel, no shell, no files. Reads only; writes nothing (the `meta` table is opened `mode=ro`, `FeedStore.feed_rows` reads).

### 3. Laptop side: fetching (`xmd/web/remote.py`, new)
- `class Remote(host, run=subprocess.run)` with `snapshot: Status | None`, `loaded_at`, `error`, a lock and a `ready` Event.
- `refresh()`: `ssh -T -o BatchMode=yes -o ConnectTimeout=10 -o ServerAliveInterval=10 <host>`, `stdin=DEVNULL`, `timeout=30`, stdout capped (e.g. 2 MB). On success replace `snapshot` + `loaded_at` and clear `error`; on any failure (missing `ssh`, timeout, exit ≠ 0, bad JSON) keep the old snapshot and set `error` to a fixed sentence plus ssh's last stderr line (`Permission denied (publickey)` etc.). Exit 255 → "could not reach the VPS". Never runs two refreshes at once.
- `host` validated against `[A-Za-z0-9][A-Za-z0-9._-]*` (an `~/.ssh/config` alias), so it can never be read as an ssh option.
- Windows-safe: `ssh` is Windows' built-in OpenSSH; keys stay in the Windows user's `.ssh`, never in the container.

### 4. Wiring
- `xmd/cli.py` (`serve` parser): VPS mode is the default, host `xmd-vps-status` (`DEFAULT_HOST` in `xmd/web/remote.py`); `--vps HOST` for another alias, `--local` for this machine's state. (Changed 2026-12-15 at the user's request: no `XMD_UI_VPS` setting.) `deploy/vps/ui-entry.sh` runs `xmd serve --local`, so the VPS's own page never asks itself over SSH.
- `xmd/web/serve.py` `serve(config, port, vps=None)`: with a host, build a `Remote`, start one `refresh()` in a background thread **before** printing the login link (so the first open is usually ready), pass it to `make_app`.
- `xmd/web/app.py` `make_app(..., remote=None)`:
  - `page()`: `state = remote.snapshot` (waits on `remote.ready` up to ~30 s on the first open) instead of `read_status(config)`; passes `remote=True`, `loaded_at`, `remote_error`.
  - New action `refresh` (POST, CSRF as every form): `remote.refresh()` then redirect `?done=refreshed` (new `MESSAGES` entry). In local mode it just redirects (a reload already re-reads disk).
  - In VPS mode every other action returns 403 "read-only: change the lists or run a brief from the phone's page", checked server-side, not only hidden.
- `xmd/web/templates/index.html`:
  - Top banner: VPS mode → "VPS data, loaded HH:MM:SS" + **Refresh** form; `remote_error` as `note bad` under it; no snapshot yet → only the error. Local mode with `s.next_run` empty → "This page shows this laptop's data. Briefs are made on the VPS: `xmd serve --vps xmd-vps-status`".
  - `{% if not remote %}` around the Run now forms, the schedule-command form, the remove buttons and both add forms.
  - Refresh button shown in both modes (in local mode it is a plain reload).

### 5. Docs (verify each command before writing it)
- `docs/remote-setup.md`: new step **3.7 The laptop's view of the VPS**: PowerShell `ssh-keygen -t ed25519 -f $HOME\.ssh\id_xmd_status` (press Enter for no passphrase), `Host xmd-vps-status` block in `$HOME\.ssh\config` (`HostName VPS_ADDRESS`, `User xmd`, `IdentityFile`, `IdentitiesOnly yes`), the `authorized_keys` line as `xmd`, then `XMD_UI_VPS=xmd-vps-status` in the laptop's `.env`. Check: `ssh xmd-vps-status` prints one JSON line; `ssh xmd-vps-status ls` is refused.
- `docs/usage.md` "The settings page": the two modes, Refresh, read-only in VPS mode, the `--vps`/`--local` flags (and the CLI table row at :91).
- `docs/remote.md`: Files table (`status-entry.sh`), Privacy table (the laptop now receives the VPS's lists and fetch state over SSH, which it already has copies of), "What limits the damage" (the status key's line), Troubleshooting rows (`Permission denied (publickey)`, timeout).

## Files

New: `xmd/web/snapshot.py`, `xmd/web/remote.py`, `deploy/vps/status-entry.sh`, `tests/web/test_snapshot.py`, `tests/web/test_remote.py`, a test in `tests/deploy/` for `status-entry.sh`.
Changed: `xmd/cli.py`, `xmd/web/serve.py`, `xmd/web/app.py`, `xmd/web/templates/index.html`, `tests/web/test_web.py`, `docs/remote-setup.md`, `docs/usage.md`, `docs/remote.md`.
No new dependency.

## Verification

- `.venv/bin/python -m pytest tests/web tests/deploy tests/test_cli.py`, then the full suite.
- Unit: snapshot round-trip equals `read_status` on a fixture repo; `from_json` rejects wrong version, wrong types, oversized fields; `Remote.refresh` with a fake `run`: success, exit 255, timeout, garbage stdout, old snapshot kept on failure, bad host alias refused.
- App (Starlette TestClient, as in `tests/web/test_web.py`): VPS mode renders snapshot values and the banner, hides action forms, refuses `/do/x-add` etc. with 403, `/do/refresh` calls `remote.refresh` and needs CSRF; local mode unchanged apart from the banner.
- `status-entry.sh`: refuses an `SSH_ORIGINAL_COMMAND`; prints valid JSON with a stand-in repo.
- Manual, by the user (cannot be checked from the container): on the VPS add the key line; on the laptop `ssh xmd-vps-status` prints JSON and `ssh xmd-vps-status ls` is refused; `xmd serve` shows the VPS's last fetch, following count and next run; Refresh after a timer run updates them; with the network off, Refresh keeps the old data and shows the error.

## Later (not in this plan)

Writing to the VPS from the laptop page (Run now, list edits) through a fixed command vocabulary, decided after this works and after a security review of a wider key.
