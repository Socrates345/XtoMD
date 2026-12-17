# The brief without the laptop: VPS and phone

Added 2026-10-06. This page explains what the update is and how it works, and is the reference for its settings, commands and files. To install it, follow **[remote-setup.md](remote-setup.md)** step by step.

## What it is

Until now the brief existed only when the laptop made it, with a local model in LM Studio. Nothing at home stays on, so away from home there was no brief. This update adds two ways to get one:

| | Where the pipeline runs | When | For |
| --- | --- | --- | --- |
| **VPS** | A small rented server, always on | Every day on a timer, and whenever the phone asks | The routine |
| **Phone alone** | Termux on the Android phone | When you run the command | A fallback: no server needed |

Neither has a GPU, so both summarize with a hosted Qwen 3.5 on Venice (`XMD_LLM_MODEL` in `deploy/env.example`). That is the one thing that leaves your machines that did not before (see [Privacy and security](#privacy-and-security)).

The laptop is unchanged. Its commands, its LM Studio setup and its brief are what they were; the new settings only exist on a machine that has a `.env`.

## How it works

```text
VPS, always on                                      Phone (Termux)
----------------------------------------------      ---------------------------------
xmd-brief.timer    daily, at its OnCalendar= hour
      |
      v
deploy/brief.sh  <---  deploy/vps/ssh-entry.sh  <--- SSH ---  button: generate-last-24h-brief
      |                        |
      v                        +--- briefs (tar) --- SSH --->  Documents/xmd-briefs, or the vault's
scripts/make_brief.py                                          _sync_playground/1_unverified
   |- fetch       -->  tweetapi.com, each feed's site                |   button: verify-downloaded-briefs
   |- digest                                                         v   (scan, then Enter)
   |                                                           _sync_playground/2_verified (synced)
   |- summarize   -->  Venice
   '- assemble    -->  digests/DATE-HOUR-24h-X-brief.md      _sync_playground/2_verified/Read later.md
                       (and .readlater/, the feeds' links)       (the readlater files' tasks, appended)
deploy/brief.sh: notify  --- HTTPS --->  ntfy.sh  ---------->  ntfy app: "brief ready"
deploy/vps/ui-entry.sh  <--- SSH tunnel to 127.0.0.1:8787 ---  button: open-settings-ui (browser)
```

- **The timer** starts `deploy/brief.sh 24h` once a day. The brief is written on the VPS and waits there.
- **A notification** tells the phone when a brief is ready, or that a run failed: see [Notifications](#notifications).
- **The phone** talks to the VPS over SSH with a key that may send exactly two requests: `run` (make a brief now) and `pull` (send me the recent briefs). Home-screen buttons send them.
- **Delivery** stops at a folder on the phone: `Documents/xmd-briefs`, or, set up as in [Into the vault](#into-the-vault), the vault's `_sync_playground/1_unverified`, from which a button moves clean briefs to the synced `2_verified`. A brief is downloaded once: `vps.sh` keeps the names in `~/.xmd-pulled`, so one moved on is not downloaded again.
- **The phone alone** runs the left-hand column itself, in Termux: same `brief.sh`, same `make_brief.py`, no SSH.
- **Each machine has its own clone and its own `.env`.** The phone's clone holds the scripts its buttons run, and its `.env` only says which VPS to ask and where briefs land. A brief asked for with a button is made on the VPS, with the VPS's `.env`: a setting changed on one machine changes nothing on the other.

### One run

`deploy/brief.sh` is the single entry point on both machines. It:

1. checks its arguments (`24h` or `since`, then optionally a number of minutes);
2. reads `.env` at the repo root;
3. takes a lock, so the timer and a run asked for from the phone never overlap;
4. runs `scripts/make_brief.py`, which checks the model answers **before** fetching, then fetches, digests, summarizes and assembles, exactly as on the laptop;
5. on the phone, copies the new briefs (X, feeds, YouTube) to `XMD_BRIEF_DEST`, and adds the feeds' new links to the readlater files there;
6. if `XMD_NOTIFY_URL` is set, sends the notification ([Notifications](#notifications));
7. if `XMD_KEEP_DAYS` is set, deletes old briefs, digests and readlater links (old exports and runs were already deleted by the fetch).

| Exit code | Meaning |
| --- | --- |
| 0 | A brief was written, or there was nothing new in the window |
| 1 | Either a chunk failed (the brief is still written, those posts as one-liners), or the model server could not be reached (nothing was fetched, the cursor did not move) |
| 2 | Bad arguments, or a model name the server does not have |
| 75 | Another brief was being made on this machine |

**A brief asked for from the phone survives a lost connection.** A brief takes minutes, and in that time a phone changes network or goes to sleep. So `ssh-entry.sh` starts `brief.sh` in a session of its own, writing to a file, and only shows the phone that file as it grows. If the connection drops, the showing stops and the VPS finishes the brief anyway. The phone then says `the connection to the VPS failed or was lost` (exit 255) and downloads nothing: tap `download-latest-daily-brief` a few minutes later. While the run is connected, the phone also sends a keep-alive every 30 seconds, so a quiet stretch does not make a mobile network drop it.

### Notifications

With `XMD_NOTIFY_URL` set in the VPS's `.env`, `brief.sh` ends each run by sending one message to that [ntfy](https://ntfy.sh) topic. The ntfy app on the phone, subscribed to the same topic, shows it as a notification:

| The run | Notification |
| --- | --- |
| Wrote a brief | **XtoMD: brief ready**, the briefs' file names and, when the feeds had news, a line of counts: `📰 3 new to read · 📺 2 new to watch · 2 for Read later` |
| Wrote a brief, but some chunks failed (exit 1) | **XtoMD: brief ready, some posts not summarized**, and the file name |
| Ended without a brief (any other exit code but 0) | **XtoMD: no brief, the run failed**, and the exit code |
| Had nothing new in the window, or found another brief being made (exit 75) | None |

- **Every run notifies, whatever started it:** the timer, or a button on the phone. For a run whose connection was lost, the notification says when `download-latest-daily-brief` will find the brief.
- **Only a file name, counts or an exit code are sent**, never what a brief says: ntfy.sh reads the text it passes on (see [Privacy and security](#privacy-and-security)).
- **A notification that cannot be sent fails nothing else.** `brief.sh` prints `the notification could not be sent` and the brief and the exit code are what they would have been.

To set it up: [step 3.5](remote-setup.md#35-notifications).

### State

Each machine has its own `xmd.db`, so its own since-run cursor and its own 14 days of history. They are not synchronized, and nothing breaks when they drift:

- `24h` covers the last 24 hours by publication date, whatever any cursor says. The timer and the `24h` buttons use it.
- `since` covers what **this machine** fetched since the last brief it made, whichever window that brief had. A run that stopped before its brief was written does not count: its posts wait for the next `since` brief. That is the brief to ask for after the timer's run failed (`generate-since-last-brief`): a `24h` one made hours later also starts hours later, and the posts in between would be in no brief.
- A new machine starts with an empty database: **Louder than usual** and the silence-based priority fill in over the first two weeks, unless you copy `xmd.db` over once.

## Files

| File | Role |
| --- | --- |
| `deploy/brief.sh` | The entry point described above (VPS and phone) |
| `deploy/common.sh` | Shared by the scripts: where the repo, its Python and its digest folder are |
| `deploy/readlater.sh` | Shared by the phone's scripts: adds a run's links to `feeds-readlater.md` or `youtube-readlater.md` |
| `deploy/env.example` | Template for `.env` on a machine that makes briefs: the VPS, or the phone alone |
| `deploy/vps/xmd-brief.service`, `xmd-brief.timer` | The daily run, as systemd units |
| `deploy/vps/ssh-entry.sh` | The only thing the phone's SSH key can run on the VPS |
| `deploy/vps/ui-entry.sh` | The only thing the settings page's SSH key can run: `xmd serve --local`, for the length of the connection |
| `deploy/vps/status-entry.sh` | The only thing the laptop's status key can run: print the VPS's state and its newest brief, which the laptop's `xmd serve` shows ([step 3.7](remote-setup.md#37-the-laptops-view-of-the-vps)) |
| `deploy/termux/setup.sh` | One-time phone setup; creates the buttons and the phone's `.env`. With `alone`, also what `phone.sh` needs (Python, the model's settings) |
| `deploy/termux/env.example` | Template for the phone's `.env` |
| `deploy/termux/vps.sh` | Phone side of `run` and `pull` |
| `deploy/termux/verify.sh` | The gate from the vault's `1_unverified` to `2_verified` (see [Into the vault](#into-the-vault)) |
| `deploy/termux/phone.sh` | A brief made on the phone alone |
| `deploy/termux/ui.sh` | Opens the settings page: the tunnel, then the page's one-time link in the browser |
| `.gitattributes` | Keeps `deploy/` in LF line endings, whatever platform commits it |
| `tests/deploy/` | Tests of the scripts above (Linux only; skipped on Windows) |

`.env` itself is git-ignored and never leaves the machine it is on.

## Settings (`.env`)

`brief.sh` reads `.env` as a shell would: no spaces around `=`, and the JSON value in single quotes. The two phone-only settings are in `deploy/termux/env.example`, the others in `deploy/env.example`.

| Variable | Used on | Meaning | When unset |
| --- | --- | --- | --- |
| `XMD_LLM_BASE_URL` | VPS, phone | The model server: `https://api.venice.ai/api/v1` | LM Studio on the same machine (the laptop's default) |
| `XMD_LLM_MODEL` | VPS, phone | The model id: Venice's is in `deploy/env.example` | `qwen/qwen3.5-9b`, LM Studio's name for it |
| `XMD_LLM_API_KEY` | VPS, phone | Your Venice key | No key is sent |
| `XMD_LLM_EXTRA_BODY` | VPS, phone | A JSON object added to every request, see below | Nothing is added |
| `XMD_TWEETAPI_KEY` or `XMD_TWITTERAPI_KEY` | VPS, phone | The X backend's key, if `sources.yaml` does not hold it | The key in `sources.yaml` |
| `XMD_BRIEF_DEST` | Phone | Folder where briefs end up; for the vault, its `_sync_playground/1_unverified` | `Documents/xmd-briefs` on the phone; no copy on the VPS |
| `XMD_BRIEF_VERIFIED` | Phone | Where `verify.sh` moves clean briefs: the vault's `_sync_playground/2_verified` | The verify button refuses to run |
| `XMD_BRIEF_REJECTED` | Phone | Where `verify.sh` moves rejected files: the vault's `.trash` | The verify button refuses to run |
| `XMD_VPS_HOST` | Phone | The VPS, as named in `~/.ssh/config` | `xmd-vps` |
| `XMD_KEEP_DAYS` | VPS, phone | After each run, delete briefs and digests older than this many days | Briefs and digests are kept |
| `XMD_NOTIFY_URL` | VPS | The ntfy topic told when a brief is ready or a run failed: `https://ntfy.sh/` followed by the topic's name | No notification |

Venice needs this extra body:

```bash
XMD_LLM_EXTRA_BODY='{"venice_parameters":{"disable_thinking":true,"include_venice_system_prompt":false}}'
```

- `disable_thinking`: Qwen 3.5 thinks by default and would spend its reply budget reasoning, so replies would come back empty. This is LM Studio's "untick Thinking", for Venice.
- `include_venice_system_prompt: false`: keeps Venice's own instructions out, so the model reads only `prompts/`.

The four `XMD_LLM_*` variables are also read by `make_brief.py`, `run_system.py` and `smoke_engine.py` when you run them by hand; `--base-url`, `--model`, `--api-key` and `--extra-body` override them. `assemble_brief.py` reuses the server and extra body the run recorded.

### Loading `.env` by hand

`deploy/brief.sh` reads `.env` itself, so the timer and the phone's buttons need nothing. A script you start yourself (`smoke_engine.py`, `make_brief.py`, `run_system.py`) only sees the settings once you have loaded them into your shell, from the repo's folder:

```bash
set -a; . ./.env; set +a
```

| Part | What it does |
| --- | --- |
| `set -a` | From here on, every variable the shell defines is also exported: the programs you start receive it. |
| `. ./.env` | Reads `.env` as if you had typed its lines. Each `NAME=value` line becomes a variable. |
| `set +a` | Turns the automatic export off again. |

- **Without it** the script falls back to its defaults and looks for LM Studio on `127.0.0.1`.
- **It lasts for that login only.** After logging out and back in, run it again.
- **It prints nothing when it works.** `echo $XMD_LLM_MODEL` should answer the model id written in `.env`. Do not echo `XMD_LLM_API_KEY`: the key would stay on screen.

## Commands

**On the VPS or the phone, from the repo:**

```bash
bash deploy/brief.sh 24h        # everything published in the last 24 hours
bash deploy/brief.sh since      # only what is new since the last brief this machine made
bash deploy/brief.sh 24h 30     # cut to 30% of the whole day (any share from 1 to 100; 30 is about the old 10 minutes)
```

**On the phone, to the VPS** (what the buttons run):

```bash
bash deploy/termux/vps.sh run 24h        # make a brief on the VPS now, then download it
bash deploy/termux/vps.sh run since 15   # the same arguments as brief.sh
bash deploy/termux/vps.sh pull           # download the briefs of the last day
bash deploy/termux/vps.sh pull 7         # ... of the last 7 days
```

A download never replaces a brief already in the folder.

By hand, the phone reaches the VPS as `ssh xmd-vps` (`ssh xmd-vps pull | tar -tf -` lists what there is to download), never as `ssh xmd@VPS_ADDRESS`: that form skips the phone's key and is refused with `Permission denied (publickey)`. It is the laptop's command.

**On the phone, alone** (no VPS, no button):

```bash
bash deploy/termux/phone.sh 24h          # made on the phone itself, then copied to the briefs folder
bash deploy/termux/phone.sh 24h 30       # ... cut to 30% of the whole day
```

**The buttons** (Termux:Widget):

| Button | Runs |
| --- | --- |
| `download-latest-daily-brief` | `vps.sh pull`: the timer's daily brief |
| `generate-last-24h-brief` | `vps.sh run 24h` |
| `generate-last-24h-brief-keep30` | `vps.sh run 24h 30` |
| `generate-since-last-brief` | `vps.sh run since`: what is new since the last brief the VPS made |
| `verify-downloaded-briefs` | `verify.sh`: scans the downloaded briefs, then on Enter moves them on and adds new feed posts to `Read later.md` (see [Into the vault](#into-the-vault)) |
| `open-settings-ui` | `ui.sh`: the settings page, in the browser, while the session stays open (see [The settings page](#the-settings-page)) |

**On the VPS, as root:**

```bash
systemctl list-timers xmd-brief.timer          # when the next daily brief is due
systemctl start --no-block xmd-brief.service   # make it now, as the timer would; returns at once
journalctl -u xmd-brief.service -e             # what the last run printed
journalctl -u xmd-brief.service -f             # follow a run in progress (Ctrl+C stops following, not the run)
```

## Into the vault

The phone can download briefs straight into the Obsidian vault, through the same gate as the laptop's `promote.ps1` (the isolated-workspace repo, "Obsidian vault bind-mounting"): a brief lands in the vault's `_sync_playground/1_unverified`, and only a deliberate tap moves it to `_sync_playground/2_verified`.

- **`1_unverified` stays on the phone.** Obsidian Sync must leave it out: on the phone, *Settings → Sync → Excluded folders* lists `_sync_playground/1_unverified`, as on the laptop. The laptop's `1_unverified` (the container's outbox) is another folder, and `promote.ps1` never sees the phone's briefs.
- **`2_verified` is synced**, so a brief moved there reaches the laptop's vault. It is never created by the script: a missing one means a setting is wrong, or Sync has not brought the folder yet.
- **Settings**, in the phone's `.env` (`deploy/termux/env.example` has them commented out): `XMD_BRIEF_DEST` the vault's `1_unverified`, `XMD_BRIEF_VERIFIED` its `2_verified`, `XMD_BRIEF_REJECTED` its `.trash`. The paths start with `$HOME/storage/shared/`, followed by the vault's folder as the Files app shows it.
- **`verify-downloaded-briefs`** (`deploy/termux/verify.sh`) checks every file in `1_unverified` as `promote.ps1` does: a `.md` file of at most 5 MB, with none of `<%`, `dataviewjs`, `$=`, `<script`, `<iframe`, `<object`, `<embed`, `javascript:`, `obsidian://`, `file:///` (literal, any case). It prints the report (each failure with its line and pattern), then waits: **Enter** moves the clean files to `2_verified` and the rest to `.trash`, under the same relative path; Ctrl+C moves nothing. It never overwrites: a name already taken, or a file changed since the report, stays in `1_unverified` and is listed. A symbolic link anywhere in `1_unverified` stops it before the scan.
- **A brief is downloaded once.** `vps.sh pull` keeps the names it has downloaded in `~/.xmd-pulled`, in Termux's own storage. To download one again, delete its line there.
- **Read later.** The new links of the feeds and YouTube briefs are downloaded with them, into one file each, without a date: `feeds-readlater.md` and `youtube-readlater.md`. If the file is still in `1_unverified`, only the links it lacks are added at its end, and nothing in it is changed; links already verified do not come back. (A download holding a line that is no task is not added: it stays apart under its dated name, for the gate to reject alone.) The gate scans these files like any other, and each line must also be one task, `- [ ] [Title](https://...) — Feed · date`, or the whole file goes to `.trash`. A task you ticked (`- [x]`) is fine, and is left out. On Enter, the tasks whose link is not in `Read later.md` yet are added at the end of that note (`XMD_READLATER_FILE`, default `2_verified/Read later.md`, started with a `# Read later` line when missing), and the file moves to `~/.xmd-readlater-done` (the time added to its name), which is neither scanned nor synced. Nothing in the note is ever changed: it is copied byte for byte with the new lines after it, and the copy replaces it in one rename, only if the note is still what the report saw (Obsidian Sync may have changed it meanwhile: then nothing is added and the file waits for the next tap). A `Read later.md` that is a symbolic link stops the gate.

The gate holds only if the phone's Obsidian runs nothing from note content (no Dataview JS, no Templater triggers). Obsidian Sync syncs plugins only when told to, so the phone's may differ from the laptop's, which `audit-obsidian.ps1` checks: look at the phone's list too (isolated-workspace's `security.md` says what to look for).

## The settings page

`open-settings-ui` connects with the page's own key (`Host xmd-vps-ui` in the phone's `~/.ssh/config`), forwards the phone's port 8787 to the VPS's `127.0.0.1:8787`, and opens the one-time login link the page prints, in the phone's browser; `ui.sh` opens that line only if it is exactly the page's own link. Keep the Termux session open while you use the page: closing it ends the connection, and the page stops on the VPS. What the page shows and does: [docs/usage.md](usage.md#the-settings-page). Setting it up: [step 3.6](remote-setup.md#36-the-settings-page).

## Privacy and security

**Who sees what:**

| | Sees | Keeps |
| --- | --- | --- |
| tweetapi.com / twitterapi.io | Your follow list (as today) | Their own logs |
| Venice | The export: the posts of the accounts you follow, handles included, and the machine's IP | By its own account no prompt and no reply ("private" models: zero retention, by contract); metadata such as IP, time and token counts |
| ntfy.sh | The topic's name, each notification's text (a brief's file name, or a failed run's exit code) and the VPS's IP | The notifications, for some hours, so that a phone that was offline still gets them |
| Each feed's site | The VPS's IP, that something calls itself `XtoMD-feeds` and asks for its feed, as any feed reader does | Their own logs |
| The VPS host | Whatever is on the disk: `sources.yaml` (keys), `sources/x.md`, `sources/rss.md` and `sources/yt.md` (what you follow), `xmd.db`, `feeds.db`, the briefs | Until you delete it |
| The phone | The briefs; when it runs alone, also the keys and the follow list, in Termux's private storage | Until you delete it |
| The laptop's page (`xmd serve`) | The VPS's follow lists, last fetch and its problems, feed states, the newest X, feeds and YouTube briefs, next run, and whether each key is set (never a key), over SSH | In memory, until the page stops |

Venice's retention is a promise that cannot be checked from outside. Handles are not masked: a post's text identifies its author anyway. As on the laptop, image tweets and priority tweets never reach the model for a summary; with `language:` set, the ones in a language you don't read are sent to it to be translated.

**What limits the damage:**

- **The phone's key is restricted.** Its line in `authorized_keys` forces `ssh-entry.sh`, which accepts `run 24h|since [PERCENT]` and `pull [DAYS]` and refuses anything else, including any request containing a character other than lowercase letters, digits and spaces. A lost phone can start a brief and read briefs. It cannot open a shell, read `sources.yaml` or copy files. Deleting the line revokes it.
- **The settings page has a key of its own**, also restricted: it can run nothing but `ui-entry.sh` (which runs `xmd serve --local` and refuses any command), and forward nothing but the phone's port 8787 to the VPS's `127.0.0.1:8787`. The page itself listens on 127.0.0.1 only, opens with a one-time link, runs no JavaScript, never shows or edits a key, and stops when the connection ends, after 30 minutes unused or after 4 hours ([usage](usage.md#the-settings-page)).
- **The laptop's status key reads and nothing else.** Its line is `restrict,command="bash .../status-entry.sh"`: no shell, no forwarding, and the script refuses any command and only reads (`xmd.db` opened read-only). The laptop's page checks what it receives before showing it (`xmd/web/snapshot.py`) and changes nothing on the VPS. Deleting the line revokes it.
- **A feed cannot reach the VPS's own network.** An address that resolves to a private, loopback or link-local address is refused, at each redirect too, and the connection is pinned to the address checked (`xmd/feeds/net.py`). Feeds declaring XML entities are refused, and a feed's text reaches the brief only escaped, a title with a vault-gate pattern withheld.
- **The app has its own user**, `xmd`, with no password and no sudo.
- **The timer's unit is sandboxed:** it can write inside the repo only (`ProtectSystem=strict`), gets a private `/tmp` and cannot gain privileges.
- **SSH is by key only** and is the only open port.
- **`.env` is readable by its owner only** (`chmod 600`) and is git-ignored.
- **The ntfy topic's name is its password.** Anyone who knows it can read the notifications and send some to your phone. It is a long random name, written only in `.env` and in the app. `curl` gets it on its input rather than its command line, so other users of the server do not see it in the process list. To change it, make a new one ([step 3.5](remote-setup.md#35-notifications)) and replace it in both places.
- **`XMD_KEEP_DAYS`** keeps old briefs and digests off the rented disk. The database, the exports and the runs are pruned on every fetch, whatever this says (`KEEP_DAYS` in `xmd/core/store.py`, `EXPORT_KEEP_DAYS` in `xmd/cli.py`).

Not covered: the VPS host can read its own disk, and agents you later run on the same server can read this app's files unless they run as another user.

## What changed in the pipeline

All of it is inert on the laptop, where none of the `XMD_LLM_*` variables is set.

- **`--extra-body JSON`** (`make_brief.py`, `run_system.py`, `smoke_engine.py`): fields added to every request as they are. The run records them in `run.json`, so `assemble_brief.py` sends the same.
- **Environment defaults:** `--base-url`, `--model` and `--extra-body` default to `XMD_LLM_BASE_URL`, `XMD_LLM_MODEL` and `XMD_LLM_EXTRA_BODY`, as `--api-key` already did with `XMD_LLM_API_KEY`.
- **Stricter schemas:** every JSON schema the model is given now says `additionalProperties: false`, which a hosted server's strict mode requires. LM Studio gets the same schemas.
- **A hosted server is not waited for.** When LM Studio is down the script still says what to open and waits; a server that is not on this machine either answers or the run stops at once, before fetching.
- **`smoke_engine.py`** now sends the item bounds a real chunk sends (`minItems`, `maxItems`) and fails if the server ignores them.

## Running it day to day

- **Change the hour:** edit `OnCalendar=` in `/etc/systemd/system/xmd-brief.timer`, then `systemctl daemon-reload`.
- **Change what the timer makes:** edit `ExecStart=` in `xmd-brief.service` (for example `brief.sh 24h 15`), then `systemctl daemon-reload`.
- **Update the code:** see [Updating the code](#updating-the-code) below.
- **Change the follow list:** edit `sources/x.md`, `sources/rss.md` or `sources/yt.md` on the machine that makes the briefs, or tap `open-settings-ui`. The laptop's copies and the VPS's are separate files.
- **See the last fetch and the next brief:** `open-settings-ui`, which also has **Run now**; on the laptop, `xmd serve` once [step 3.7](remote-setup.md#37-the-laptops-view-of-the-vps) is done (read-only).
- **Revoke the phone:** delete its line from `/home/xmd/.ssh/authorized_keys`.
- **Move to another VPS:** set up the new one, then copy `sources.yaml`, `sources/`, `.env` and, if you want its history, `xmd.db` and `feeds.db` (without it, each feed starts again with only its last 24 hours).
- **Cost:** at Venice's listed price for the model in `deploy/env.example` on 2026-10-21 ($0.15 per million tokens in, $1.00 out), a brief costs about three cents: the summaries of 14 runs averaged 56K tokens in and 11K out (27K to 104K in), and the section summaries and translations, which are not counted, add an estimated 25K in and 6K out. Each machine that makes briefs fetches for itself, so the VPS's daily run adds its own calls to your X backend's quota.

### Updating the code

1. **On the laptop:** commit and push, new files included (`git add -A`).
2. **On the VPS, as `xmd`:**

   ```bash
   cd ~/XtoMD
   git pull
   git log --oneline -1        # shows the commit you just pushed
   ```

   Logged in as root? `su - xmd` first: a pull made as root leaves root-owned files that the timer's run cannot write to.

That is usually all. The code is installed in editable mode, so the pulled files are what runs, and the timer uses them on its next run with nothing to restart. Two cases need one more step:

| If this changed in the repo | Then also run |
| --- | --- |
| `pyproject.toml` (dependencies) | As `xmd`: `.venv/bin/pip install -e .` |
| `deploy/vps/xmd-brief.service` or `xmd-brief.timer` | As root, the two commands below: the files in `/etc/systemd/system/` are copies. |

```bash
cp /home/xmd/XtoMD/deploy/vps/xmd-brief.service /home/xmd/XtoMD/deploy/vps/xmd-brief.timer /etc/systemd/system/
systemctl daemon-reload
```

`git diff --stat HEAD@{1}` right after the pull lists the files it changed, if you are not sure.

- **Your settings are never touched.** `.env`, `sources.yaml`, `sources/`, `digests/` and `xmd.db` are git-ignored.
- **`git pull` refuses because of "local changes":** a tracked file was edited on the VPS; `git status` names it. `git restore FILE` drops that edit, then pull again.
- **The phone** updates the same way: `git pull` in `~/XtoMD` inside Termux, then `bash deploy/termux/setup.sh` again when the buttons changed (`setup.sh alone` if you make briefs on the phone too: it also installs changed dependencies).
- **A clone made from the `remote` branch** (before it was merged into `main`) keeps pulling that branch. Switch it once, as `xmd` on the VPS and in Termux on the phone: `git fetch origin && git switch main`.

## Limits

- **Only partly run for real.** On 2026-10-06 the smoke test reached Venice from a VPS: the key, the thinking switch and the closed schemas work (lines 1 and 2 `OK`). A whole brief on Venice, the systemd units and everything in Termux have not been run yet; the scripts were tested with stand-ins (`tests/deploy/`). The notifications (added 2026-10-18) were sent by the real `curl` to a local listener, not to ntfy.sh. Expect a small fix or two on first use.
- **A run stopped by its time limit sends no notification.** systemd kills a run that goes past `TimeoutStartSec=` in `xmd-brief.service` before `brief.sh` can send anything. If the daily notification did not come, `journalctl -u xmd-brief.service -e` says why.
- **Whether Venice enforces the item bounds is not known.** It accepts `minItems`/`maxItems` (no `HTTP 400`), but that same day the full-chunk test was cut off at 1,500 tokens, a cap tighter than a real chunk's. The test now gives 20 items the 2,300 tokens a real chunk gets and, when a reply is still cut off, says whether it held more items than allowed (bounds ignored) or longer ones. If the bounds are ignored, only the prompt limits a reply, and a chunk that overruns its budget is retried once, then listed under "Not summarized": `scripts/run_stats.py` counts those.
- **A scheduled run on the phone is not dependable.** Android decides when background work runs. That is why the VPS is the routine.
- **The model on the phone itself is not set up.** When a phone can hold Qwen 3.5 9B in memory, a local server (llama.cpp's `llama-server`) can replace Venice: point `XMD_LLM_BASE_URL` at it and remove `XMD_LLM_EXTRA_BODY`. On a Pixel it runs on the CPU, so expect about an hour per brief (an estimate).
- **Delivery ends at a folder.** Nothing writes into the Obsidian vault for you.

## Troubleshooting

| You see | Cause and fix |
| --- | --- |
| `cannot reach the server, nothing was fetched` | The machine cannot reach Venice (network, or a typo in `XMD_LLM_BASE_URL`). A hosted server is not waited for: run it again. |
| `the server did not answer (... ReadTimeout ...): asking again` | Venice left one call without an answer. The run asks once more by itself and carries on: nothing to do. If the second try gets none either, it stops with `warm-up failed, nothing was run` or `the model did not answer, nothing was fetched`: make the brief again (`systemctl start --no-block xmd-brief.service`, or `generate-last-24h-brief`). |
| `the model did not answer ... spent its tokens thinking`, or empty replies | `XMD_LLM_EXTRA_BODY` is missing or lost its single quotes. |
| `HTTP 401` | The Venice key is wrong: check `XMD_LLM_API_KEY` in `.env` (no spaces, no quotes, the whole key). |
| `HTTP 402 ... Insufficient USD or Diem balance` | The account has no credit left: add some in Venice's API settings. |
| `HTTP 402 ... API key DIEM spend limit exceeded` (or `USD spend limit`) | The key has its own daily cap, and it is 0 or used up, whatever the account's balance. In Venice's API settings, clear the key's Epoch Consumption Limits or raise them (0.25 covers many briefs), or make a new key without them and put it in `.env`. A cap that was simply used up comes back with the next 24-hour epoch. |
| `LM Studio's server is not answering at http://127.0.0.1:1234/v1` on the VPS or phone | `.env` is missing or has no `XMD_LLM_BASE_URL`, so the scripts fell back to the laptop's default. |
| Smoke test: `FAIL` on line 2 or 3 with `HTTP 400`, or `does not enforce maxItems` | Venice does not take the item bounds: see [Limits](#limits). |
| Smoke test: `cut off by the 2300-token cap after N item(s) of at most 20` | The model's items are longer than a real chunk has room for (100 tokens each). Run it again: if it repeats, expect some chunks under "Not summarized" in a brief. |
| Laptop page: `Refresh failed: could not reach the VPS as xmd-vps-status: ... Permission denied (publickey)` | The VPS does not know the status key, or `~/.ssh/config` on the laptop names another key: redo [step 3.7](remote-setup.md#37-the-laptops-view-of-the-vps) items 1 and 2, then `ssh -T xmd-vps-status` must print one long line. |
| Laptop page: `Refresh failed: the VPS runs another version of XtoMD` or `the VPS could not read its state (exit 127)` | The VPS's code is older than the laptop's: [update it](#updating-the-code). |
| Laptop page: `the VPS's Python packages are missing or old` | The code was updated but not its packages (`pyproject.toml` changed, or another branch was switched to): as `xmd`, `cd ~/XtoMD && .venv/bin/pip install -e .`. The daily brief needs them too. |
| `PTY allocation request failed on channel 0` from `ssh xmd-vps-status` | Harmless: that key may not open a terminal. Add `-T` to leave the message out. |
| Laptop page: `Refresh failed: the VPS did not answer within 30 seconds` | No network, or the VPS is down: press **Refresh** again later. The page keeps showing the last answer. |
| `a brief is already being made on this machine` (exit 75) | The timer's run and yours overlapped, or you asked again after a lost connection while the first brief was still being finished. Wait a few minutes, then `download-latest-daily-brief`. |
| `the connection to the VPS failed or was lost` on the phone | No network, or it dropped during the run. A brief that had started is finished on the VPS all the same: `download-latest-daily-brief` in a few minutes. If it never arrives, the run had not started: ask again. |
| Nothing new for a while after `[2/5] fetch` | The fetch is the long step: the X backend limits how fast accounts are read. It prints `fetching sources: N/TOTAL` every 30 seconds. |
| `allowed: run 24h\|since [PERCENT] \| pull [DAYS]` | The VPS refused a request the phone's key may not make. That is the limit working. |
| `Permission denied (publickey)` from the phone | **First the command:** on the phone it is `ssh xmd-vps`, not `ssh xmd@VPS_ADDRESS`. Only the name `xmd-vps` makes SSH offer the phone's key (the `Host xmd-vps` lines of `~/.ssh/config`); given the address it offers none, even though the same command works from the laptop. **Refused with `ssh xmd-vps` too:** the server does not know the key the phone offers. Compare fingerprints: `ssh-keygen -lf ~/.ssh/authorized_keys` on the VPS as `xmd`, `ssh-keygen -lf ~/.ssh/id_xmd.pub` in Termux. **Not listed on the VPS:** the line was added as root (so to root's file), glued to the end of the laptop's line (the VPS then lists one key, with `command="bash ...` in the middle of its line), or changed while being copied; [step 3.3](remote-setup.md#33-the-key) has the repair for each. **Listed:** the phone offers another key or asks another user: `ssh -G xmd-vps \| grep -E "^(hostname\|user\|identityfile) "` must show the server's address, `xmd` and `id_xmd`. |
| `config error: ...` as soon as `brief.sh` starts | `sources.yaml` on this machine: the message names the file or the setting. A path setting left empty (`storage:`, `digest_dir:`) means its default, `xmd.db` and `digests`. |
| The timer's run fails with `Read-only file system` | `storage:` or `digest_dir:` in `sources.yaml` points outside the repo, the only place the unit may write. |
| `no .../.venv/bin/python` | The virtual environment was not made on this machine: `python3 -m venv .venv && .venv/bin/pip install -e .`. On the phone: `bash deploy/termux/setup.sh alone`. |
| A button does nothing | Settings > Apps > Termux > **Display over other apps**: allow. |
| `[Process completed (signal 9)]` in Termux | Android killed the run: battery **Unrestricted** for Termux, and **Disable child process restrictions** in Developer options. |
| `can't resolve timezone ...: no timezone database found` on the phone | `.venv/bin/pip install tzdata` (`setup.sh alone` does it). |
| `pip` fails building PyYAML on the phone | `pkg install -y clang libyaml`, then `bash deploy/termux/setup.sh alone` again. |
| **Louder than usual** is missing | The machine's database is new: it fills in over two weeks, or copy `xmd.db` once. |
| `the notification could not be sent (XMD_NOTIFY_URL in .env)` | `curl` failed, and its own line just above says why: no network, `curl` not installed (`apt install curl`, as root), or a typo in the URL. The brief is not affected. |
| No notification, and no such line | The app is not subscribed to the same topic: compare the name in the app with the end of `XMD_NOTIFY_URL`. If the names match, Android is stopping the app in the background: Settings > Apps > ntfy > Battery: **Unrestricted**. |
