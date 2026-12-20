# Using XtoMD

The [README](../README.md) covers the install and the daily command. This page has the rest: every command and flag, the settings, what the brief holds, how big it is and how to cut it, and what to do when something goes wrong.

## Daily use

```bash
. .\.venv\Scripts\Activate.ps1
python extras\run_headless.py --24h             # digests/<date>-<hour>-24h-X-brief.md, last 24 hours
python extras\run_headless.py --since-last-run  # or: only what's new since your last digest
python extras\run_headless.py --24h --keep 30   # short on time: 30% of the whole day (about the old 10 minutes)
```

`run_headless.py` starts LM Studio's server, loads the model, fetches, digests, summarizes and assembles the brief, then stops the server again — the GUI never needs to open. `--24h` is everything published in the last 24 hours; `--since-last-run` is only what was fetched since your previous digest, so it's short when that was recent. Either one moves the since-run cursor, once its brief is written (a run that stops before leaves its posts to the next `--since-last-run` brief); you choose the window every time, there's no default. `--keep PCT` keeps that share of the whole day (see [Brief size](#brief-size)); without it the brief is as long as the day was.

**Prefer to manage LM Studio's server yourself** (Developer tab, GUI open)? `make_brief.py` takes the same flags and writes the same output, it just expects the server already running:

```bash
python scripts\make_brief.py --24h
```

### Manual, step by step

Useful to inspect or retry one stage. **These scripts never start LM Studio**: the server must be running, with the model loaded, before `run_system.py`, and still running for `assemble_brief.py` (it asks the model for the section summaries and translations). `run_headless.py` stops the server when it finishes, so after a headless run it is down. Start it in the app (Developer tab, then load the model), or from a terminal with `lms`, as below:

```bash
lms server start --port 1234 --bind 127.0.0.1               # or: LM Studio app, Developer tab
lms load qwen/qwen3.5-9b --context-length 8192 --ttl 1800   # --ttl: unloads itself after 30 idle minutes
xmd fetch
xmd digest --window 24h                                     # or --window since-run (the default)
python scripts\run_system.py --model qwen --keep 30         # summarizes the newest export (or --compression 0.25)
python scripts\assemble_brief.py                            # writes digests\<date>-<hour>-<window>-keep30-X-brief.md
lms unload qwen/qwen3.5-9b
lms server stop
```

`run_system.py` takes no window flag: `--24h` and `--since-last-run` belong to `make_brief.py` and `run_headless.py`. It summarizes the newest export that `xmd digest` wrote, whatever window that digest covered.

### Redo a brief with another share of the day

Same tweets, shorter or longer brief. Skip `xmd fetch` and `xmd digest`: a new digest covers a different window and moves the since-run cursor. A new brief never replaces an earlier one: its name carries the share it keeps (`-keep30`), and a name already taken gets a number (`...-brief-2.md`).

**Quick:** re-cut the run you already have. Only the image and priority tweets change, the summaries stay as long as they were. It needs the model only to translate tweets it newly shows, when `language:` is set; with the server down they stay as posted:

```bash
python scripts\assemble_brief.py --keep 30
```

**Thorough:** summarize again, so the summaries are sized for the share too. It only differs from the quick way when the new share changes the compression (a small share): `python scripts\run_system.py --keep 30 --dry-run` prints the compression it would use, without calling the model.

```bash
lms server start --port 1234 --bind 127.0.0.1
lms load qwen/qwen3.5-9b --context-length 8192 --ttl 1800
python scripts\run_system.py --model qwen --keep 30
python scripts\assemble_brief.py
lms unload qwen/qwen3.5-9b
lms server stop
```

A run stays in `digests\.runs\`, and its export in `digests\.export\`, for `EXPORT_KEEP_DAYS` days (`xmd/cli.py`): until then `assemble_brief.py --run LABEL` assembles it again.

### Away from the laptop

No laptop, no LM Studio: a small VPS makes the brief every day on a timer, and the phone (Termux on Android) asks it for another one or downloads what it made. The phone can also run the whole pipeline alone, as a fallback. Both summarize with a hosted model on Venice, so there the export leaves your machine. **[remote.md](remote.md)** explains how it works (who sees what, settings, commands, troubleshooting); **[remote-setup.md](remote-setup.md)** installs it step by step.

```bash
bash deploy/brief.sh 24h        # on the VPS or the phone: reads .env, then runs make_brief.py --24h
bash deploy/brief.sh 24h 30     # ... cut to 30% of the whole day
```

On those machines `.env` (from `deploy/env.example`) names the model server once: `XMD_LLM_BASE_URL`, `XMD_LLM_MODEL`, `XMD_LLM_API_KEY`, `XMD_LLM_EXTRA_BODY`. The scripts read them from the environment, so nothing changes on the laptop, where they are not set.

## Commands

Run all commands from the repo root. `--config` and `--version` go before the subcommand: `xmd --config other.yaml fetch`.

| Command | Flag | Default | What it does |
| --- | --- | --- | --- |
| `xmd` | `--config PATH` | `sources.yaml` | Settings file. |
| `xmd` | `--version` | | Print the version and exit. |
| `xmd fetch` | `--loop [SECONDS]` | one pass; `900` with no value | Keep fetching, pausing `SECONDS` between passes; `Ctrl+C` stops. Fills the store only, builds no digest. |
| `xmd digest` | `--window {since-run,24h}` | `since-run` | `since-run`: everything *fetched* since the last digest (the last 24 h on a first run). `24h`: a fixed rolling 24 hours by *published* date. Any digest moves the since-run cursor. Writes nothing if the window is empty. |
| `xmd digest` | `--full` | off | Also write the full digest, `<stamp>.md`. |
| `xmd digest` | `--quick` | off | Also write the quick digest, `<stamp>-quick.md`. |
| `xmd sources` | | | List the configured handles with their group. |
| `xmd feeds list` | | | The feeds `sources/rss.md` and `sources/yt.md` list, each with its last fetch (ok, unchanged, or failed and why). |
| `xmd feeds fetch` | | | Fetch the feeds now. A brief fetches them itself: this is for checking a new list. |
| `xmd feeds brief` | `--no-fetch` | fetches first | Fetch the feeds, then write the [RSS and YouTube briefs](#feeds) of what is new (`--no-fetch`: from what was fetched already). |
| `xmd feeds add ADDRESS` | `--name`, `--group`, `--yes` | asks before adding | Find the feed behind a site's address (or take `substack:NAME`, `youtube:UC...`, a feed URL), show its 3 latest titles, add it to `rss.md`. With no feed found, it says where most of the page's links go (`/Post/ (60)`). |
| `xmd feeds add ADDRESS` | `--page PREFIX` | | The site has no feed: watch the page instead, its posts being its links under `PREFIX` ([Pages without a feed](#pages-without-a-feed)). |
| `xmd feeds import-opml FILE` | `--write` | print only | The `rss.md` lines for another reader's export (Feedly, Inoreader...): folders become groups, feeds already listed are left out. |
| `xmd serve` | `--port` | `8787` | The settings page on 127.0.0.1 (needs `pip install -e '.[ui]'`): see [The settings page](#the-settings-page). |
| `xmd serve` | `--local`, `--vps HOST` | the VPS, as `xmd-vps-status` | Shows the VPS's state, read-only, asked over `ssh xmd-vps-status` (or `HOST`); `--local` shows this machine's instead. |

None of `xmd feeds` and `xmd serve` needs the X key. `xmd feeds fetch` and `brief`, and `add` or `import-opml --write` when they write, wait up to 5 seconds for a brief being made, then say to try again (exit 75): they never write to a list a brief is reading.

`xmd fetch` keeps tweets in `xmd.db` (SQLite, deduped by tweet URL) for `KEEP_DAYS` days after fetching them (`xmd/core/store.py`): each fetch deletes the older ones and never stores a tweet posted before that, such as the newest tweet of an account quiet for longer. Each fetch also deletes the exports and runs (`digests/.export/`, `digests/.runs/`) last written more than `EXPORT_KEEP_DAYS` days ago (`xmd/cli.py`); digests and briefs are left alone. Its per-source lookback is sized to the time since your last fetch — narrower on a quick re-run, capped at 7 days after a longer break. A source that fails to fetch does not stop the others: after each pass `xmd fetch` lists the handles that failed, with the reason, so you can spot an account that changed its @.

`xmd digest` writes to `digests/`, by default only what the brief is made from — the LLM export (`.export/<stamp>.txt` + `.map.json`, priority and image tweets left out on purpose) and the id of every item in the digest (`.export/<stamp>.items.json`). On request: `<stamp>.md` (`--full`, the full archive) and `<stamp>-quick.md` (`--quick`, one line per regular post, priority and image tweets whole).

## Config

**`sources/x.md`**: one X handle per line, then `variable:value` fields between `|`, in any order. `## group` headers split the handles into sections and take variables too. `//` starts a comment. See `sources.example/x.md`.

| Variable | Goes on | Values | What it does |
| --- | --- | --- | --- |
| `name` | handle | any text | Shown instead of `@handle`. |
| `priority` | handle | `high`, `normal` (default) | `high`: its tweets come first and are shown in full. |
| `reposts` | handle, group | `on` (default), `off` | `off`: its plain retweets (reposts) are dropped. One with its own comment is kept. |
| `images` | handle, group | `on` (default), `off` | `off`: its tweets are kept as text, without their pictures. A tweet of pictures alone is dropped. |
| `only` | handle, group | keywords, e.g. `only:airdrop, points` | Keeps only the tweets that have one of them. |
| `hide` | handle, group | keywords | Drops the tweets that have one of them. |
| `ads` | handle, group | `on` (default), `off` | `off`: the model reads its posts when the brief is made and hides the ads. |
| `level` | handle, group | `high`, `normal` (default), `low` | How much of the group, or of the account, the brief keeps. |
| `recap` | group | `on`, `off` (default) | `on`: a group only worth its overall picture. |

- `priority:high`: the source's tweets sort first in their section, stay whole in the quick digest and appear in full under **★ Priority** in the brief. Also applies, unmarked, to a tweet from someone who hadn't posted in over 15 days, including someone with no earlier post left in your database: they have been silent at least since its oldest fetch. So does the first tweet of a handle you just added (it can't be told from a silent one), but not in a database whose oldest fetch is too recent to tell, as after a fresh install.
- Keywords: with both `only` and `hide`, a tweet needs a keyword of `only` and none of `hide`. A keyword counts from the start of a word, in any case (`ad` finds `ads` and `#ad`, not `made`), in the tweet or in the post it retweets or quotes. One that holds a `#`, a `//` or a comma goes in double quotes.
- `images:off`: for an account whose pictures add nothing to what it says. Its tweets lose their pictures, so they're no longer image tweets: the brief summarizes them like any other post instead of showing them whole. Its text is left as posted, links included. A tweet with no words left (links aside) is dropped, counted as `pictures only`.
- `reposts`, `images`, `only` and `hide` on a group hold for each of its handles: a handle's own `reposts` or `images` wins, its keywords are added. They act at fetch, like `filters:` in `sources.yaml`: a filtered tweet is never stored, so changing the variable later does not bring it back, and `xmd fetch` says how many it filtered out and why. The 15-day rule above only sees what is stored: an account left with few tweets shows them under **★ Priority**.
- Repeats, with no variable: `xmd fetch` also drops a tweet its account already posted: the same words (links to X itself left out), and for a tweet with pictures the same pictures, byte for byte (a disclaimer image posted every day, say). Once in a fetch it is counted as a duplicate, already stored as a repeat. The first copy still shows, and again once the database has forgotten it (`KEEP_DAYS` in `xmd/core/store.py`); a picture changed at all (a date edited in it) is another picture.
- `ads:off`: for an account that advertises itself in words that change every time, which no keyword catches. When the brief is made, before the summaries, the model reads each of its posts, pictures included (`prompts/ads.md`): an ad is neither summarized nor shown, and the brief ends with a link to each one hidden, so a wrong call is a click away. On a group it holds for each handle that does not say `ads:on`. Nothing is dropped at fetch: the digests still show the ads, and changing the variable takes effect on the next brief. A tweet with no words (a picture alone) is not judged: the repeat rule above is what catches those.
- `recap:on`: a group only worth its overall picture. The quick digest collapses it; the brief sorts it into themes (a share of its words set by `THEME_SHARES` in `xmd/summary/chunk.py`, roughly one theme per 5 posts), each saying what its posts say and linking the few it cites (`MAX_THEME_IDS` in `xmd/summary/chunk.py`); the full digest still lists every tweet. Its image tweets are not collapsed: they are shown whole, pictures and text, above the themes (in the quick digest too).
- `level:high` or `level:low`: ×1.5 or ×0.5 of the usual share for the summaries. On a handle it is that account's own and wins over its group's (`level:normal` too, in a high or low group). A recap group ignores a level, its handles' too. Under `--keep`, image tweets get room by their group's level only.
- A list written the old way still loads: `handle | Display Name | priority`, and `## group | recap` or `| high`.

**`sources/rss.md`**: one feed per line, the same grammar as `x.md` with a feed where the handle would be (see [Feeds](#feeds)). A feed is its URL (a site's own address works too: [its feed is found](#a-sites-address)), or `substack:NAME` (`https://NAME.substack.com/feed`), or `youtube:UC...` (a channel's feed, by the 24-character id from its page). As a URL holds `//`, a comment starts only at the beginning of a line or after a space.

| Variable | Goes on | Values | What it does |
| --- | --- | --- | --- |
| `name` | feed | any text | Credited instead of the feed's own title. |
| `priority` | feed | `high`, `normal` (default) | `high`: its new posts come first in their group. |
| `readlater` | feed, group | `on` (default), `off` | `off`: its new posts are listed in the brief without a box to tick. |
| `recap` | feed (`rss.md` only) | `off` (default), `on` | `on`: its new posts are summed up by the model in a few items, each a bold headline, a sentence or two and the links of its posts, with no box. For a busy news feed. Without a model its titles are listed, one per line. |
| `only` | feed, group | keywords | Keeps only the posts whose title or subtitle has one of them. |
| `hide` | feed, group | keywords | Drops the posts whose title or subtitle has one of them. |
| `page` | feed | a path, e.g. `page:/Post/` | The address is a web page with no feed: its links under that path are its posts ([Pages without a feed](#pages-without-a-feed)). |

**`sources/yt.md`**: the YouTube channels you follow, one per line, in the same grammar as `rss.md` (groups, `name`, `priority`, `readlater`, `only`, `hide`; no `page`). A channel is `@channel_name` (as in `https://www.youtube.com/@channel_name`, which works too) or `youtube:UC...`. A handle's page is no feed: its feed (`videos.xml?channel_id=UC...`) is [found at the first fetch](#a-sites-address), from the RSS link or the channel id the page names. Its videos go to the YouTube brief; a channel listed in both files is read once, as `rss.md` lists it. The settings page has a YouTube card for it.

**`sources.yaml`**: your API keys and settings — see `sources.example.yaml`.

## Feeds

Substack newsletters, blogs, any RSS or Atom feed and YouTube channels, listed in `sources/rss.md` and `sources/yt.md`. Without either file nothing here runs and only the X brief is written.

- **Three briefs.** The X brief (`<date>-<hour>-24h-X-brief.md`) carries tweets only. The feeds have two briefs of their own, which need no model (only a `recap:on` feed is summed up by one): the **RSS brief** (`<date>-<hour>-rss-brief.md`, news to read from `rss.md`) and the **YouTube brief** (`<date>-<hour>-youtube-brief.md`, the channels of `yt.md` and any YouTube feed in `rss.md`). Each is written only when its kind has something new, and travels to the phone and the vault as the X brief does (its name ends in `-brief.md`).
- **When.** `make_brief.py` fetches the feeds and writes their briefs first, before it even asks the model (with `--no-fetch`, it writes them from what was fetched already). So a day with no tweets, or a model that is down, still has them, and nothing a feed does can stop the X brief: a feed that fails is a line in the run's output and at the end of its brief. `xmd feeds brief` does the same alone, and the settings page's **Fetch & make their briefs now** button runs it.
- **What is new.** A post is announced once, in the first brief after it is fetched, and never again. On a feed's first fetch only what it published in the last 24 hours counts (`FIRST_FETCH_HOURS`, `xmd/feeds/store.py`), so subscribing to a blog does not bring its archive; a post first seen when it was already more than 7 days old is never announced (`STALE_DAYS`). A post its feed has dropped, and a feed taken out of `rss.md`, are forgotten after 90 days (`FORGET_DAYS`). The feeds' memory is `feeds.db`, next to `xmd.db`.
- **In the brief.** `# RSS brief — date` (or `# YouTube brief — date`), a count (`**5 new from 3 feeds**`), then `## 📰 New to read — N` (`## 📺 New to watch — N`): one task per post, `- [ ] [Title](link) — Feed · summary`: its title linked, the feed's name and the first 20 words of its subtitle, by group in the list's order, `priority:high` feeds first. In the YouTube brief a video is no task but a paragraph of its own, a blank line between two (so `readlater:off` changes nothing there), its thumbnail above its text (`![|400](https://i.ytimg.com/vi/<id>/mqdefault.jpg)`, shown 400 pixels wide in Obsidian, `THUMBNAIL_WIDTH` in `xmd/feeds/announce.py`; loaded from YouTube's image server when the note is opened; the settings page shows it as a link) and an `[Invidious](https://redirect.invidious.io/watch?v=<id>)` link under it: the same video by its id, on the Invidious project's page where you pick an instance (set `INVIDIOUS` in `xmd/feeds/announce.py` to an instance's address to go straight there; nothing is asked of it until you open the link). In a paragraph of several videos these links are numbered in the videos' order (`Invidious: [1](…) · [2](…)`). A channel with more than 3 videos in a day (`THUMBNAILS_A_DAY`) has 3 with their thumbnail and the rest of that day as links in one more paragraph (`**Channel** · 4 more that day`). Shorts (told by their link, `youtube.com/shorts/…`) come last, after every group's videos, under `### 🎬 Shorts — N`, with the same limit of thumbnails; the count at the top includes them. A day's videos that are tracks of one album are one paragraph, `💿 **Album** — Channel · 12 tracks`, with one cover and the tracks as links: YouTube's own art tracks (described "Provided to YouTube by …"), or 3 or more videos whose titles all share the album's name and are music (a word such as "Official Audio" in most titles, or a `- Topic`/VEVO channel). A feed marked `recap:on` is summed up (`prompts/recap_feed.md`, `xmd/feeds/recap.py`): `**Feed** · 11 new, summed up`, then at most 8 items per 40 posts, `**Headline** — a sentence or two [1](link) · [2](link)`, and one line per post no item covers. It is asked of the server the X brief uses (`XMD_LLM_*`, from the environment or `.env`), once and without waiting; an item with a number, handle or ticker its posts lack is dropped. When the model is down or its reply is unusable, the posts are listed by title, one per line, and the brief says so. From 3 posts on (`MIN_POSTS`). A subtitle that is only an aggregator's link label ("Comments", "12 comments", hnrss's "Article URL: … Comments URL: …") is left out. A brief lists 300 posts at most (`IN_BLOCK`, `xmd/feeds/announce.py`); the rest wait for the next one (`… and 4 more, in the next brief`). A feed that failed, or that says it moved (HTTP 301), is named at its end. A title holding one of the vault gate's patterns is withheld, never rewritten.
- **Your own lists.** The brief is all that is written. What you want to keep to read or watch, you copy from it into a note of your own: nothing here adds to one or reads it, except [readlater](../readlater/README.md), which summarizes a note's links when you ask.
- **Only once marked shown.** The posts are marked as said only after their brief is written: a brief that fails to be written leaves its posts to the next one, and costs the other kind nothing.
- **How it asks.** Each feed straight from its site (no RSSHub or other service in between), as `XtoMD-feeds/<version>`, with the ETag and Last-Modified of the last answer, so an unchanged feed costs its site almost nothing. 4 sites at a time, one request at a time per site, 2 minutes for the whole fetch (`RUN_SECONDS`, `xmd/feeds/fetch.py`), 5 MB at most per feed. A feed those 2 minutes do not reach has not failed: it is not held back, and the next fetch starts with it. A long `yt.md` can need several fetches the first time, when each `@channel` page is read to find its feed; after that only the feed is asked, which is much quicker. A failing feed is asked again after 1, 2, 4... hours, at most a week apart, and a `Retry-After` is honoured.
- **Pages without a feed.** <a id="pages-without-a-feed"></a>For a site with none, `https://site.example/ | page:/Post/` watches the page itself: each link to the same site whose path starts with `/Post/` is a post, titled by the link's text. A link the page did not show before is a new post; on the first fetch every link counts as already there, so the site's archive is not announced. Such a post has no date and no subtitle. It works on a page that lists its posts as plain links (most hand-made blogs); a page built by JavaScript shows none. `xmd feeds add https://site.example/` suggests the prefix when it finds no feed.
- **A site's address instead of its feed.** <a id="a-sites-address"></a>When a listed address answers with a web page, the fetch looks up its feed as `xmd feeds add` does (the feeds the page names, then `/feed`, `/rss`, `/feed.xml`, `/atom.xml`, `/index.xml`, `/rss.xml` at its root: `COMMON_PATHS`, `xmd/feeds/discover.py`), reads it at once and asks it instead from then on. The feed found is kept in `feeds.db` (`found_url`), never written to `rss.md`; `xmd feeds list` and the web page show it. If that feed later stops being one, it is looked up again. No feed at all: the page itself is watched, as a `page:` line would, under the path most of its own links start with (`/Post/`), kept in `feeds.db` (`found_page`); its new links are new posts in the next brief, whose notification counts them. Neither a feed nor such links: it fails as any other feed, with the parser's reason and where the answer came from (`not a feed (text/html from https://...)`). A `page:` you write yourself wins over the path found. A lookup starts only while the fetch's 2 minutes last, else it waits for the next try.
- **What it refuses.** An address that is not http(s), or a host that resolves to a private, loopback or link-local address (checked again at each redirect, and the connection pinned to the address checked); a feed declaring XML entities; a body that is not a feed. The fetch reads no proxy setting from the environment.

## The brief

**What you get**, in `digests/<date>-<hour>-<window>-X-brief.md` (the date and hour the brief was written, on the `timezone:` clock in `sources.yaml`, Europe/Paris by default; `-keep30` before `-X-brief` when cut to a share of the day; `-2`, `-3`... after it rather than replace an earlier brief of the same name):

- A header: date, its size (`~900 lines · 231 pictures`; cut to a share of the day, what was cut), a link to the full digest if `--full` wrote one.
- **★ Priority**: every priority tweet, in full (one line each when a small `--keep` needs it). A post that several of them retweeted or quoted comes first, shown once, with their comments listed under it (the quick digest does the same).
- **Trending**: stories two or more sources posted.
- One section per group, most important first (`high`, normal, `low`, recap last). Each opens with **In short** (written by the model) and **Louder than usual** (names posted far above their normal volume over the last 14 days, counted not guessed), then the group's image tweets whole (a post with more than 4 pictures shows none: `🖼 7 pictures: Post Link` instead, `MAX_PICTURES` in `xmd/summary/brief.py`; the same goes for priority tweets), summary bullets linking to the posts they cite (🔥 marks a repeated story), and retweet themes.
- **Fetch report**, only when the fetch had trouble, so that you never have to read a log for it: the accounts the backend no longer knows (renamed, suspended or deleted: correct or remove them in `x.md`), the sources that failed for another reason and why (a server error, say: the next fetch tries again), and the fetch's warnings. It ends the brief, and the header says it is there (`⚠ 2 sources not fetched`). The full and quick digests carry the same section.

**Languages.** Set `language:` in `sources.yaml` to the languages you read (`accepted`) and the one of them the rest is turned into (`translate_to`). A summary of posts in an accepted language stays in that language; posts in any other language, or a story told in several, are summarized in `translate_to`. The tweets the brief shows as posted (priority, images, trending, "Not summarized") are tagged by the model and, when not in an accepted language, translated with the original quoted under them (`🌐`); a number or handle the original lacks gets a ⚠. This happens only while the brief is written: the store and the digests keep every post as it was posted. `assemble_brief.py --no-translate` skips it for one run.

Priority and image tweets never reach a model for a summary; with `language:` set, the ones in a language you don't read are sent to it to be translated. Retweets with your own comment count as regular posts; plain retweets become a few themes (about 4% of their words).

**Checks.** Nothing the model writes is taken on trust: a cited post number not in the chunk is removed (an item left with no real source is dropped); a number, `@handle` or `$ticker` none of the cited posts contain is not marked in the brief, `run_stats.py` counts them; a reply that's cut off, not JSON, or far too short is retried once, then falls back to one-liners under "Not summarized".

**Files.** `digests/.runs/<label>/` is one run (`run.json`, one JSON per chunk, `sections.json`); read it with `run_stats.py`; `xmd fetch` deletes old ones (see `xmd fetch` above). `digests/` is git-ignored. On the laptop the summarizing is local, to a server on your own machine; a `--base-url` anywhere else is warned about, and is what a VPS or a phone uses ([Away from the laptop](#away-from-the-laptop)). `xmd fetch` sends your follow list and API key to whichever provider you chose (twitterapi.io or tweetapi.com).

### Brief size

**What the header says.** `**~900 lines · 231 pictures**`: the brief's non-blank lines and its pictures, the lines rounded to ten from a hundred on. It is a size, not a reading time: you skim, so how long a brief takes depends on what catches your eye and the links you open, not on how long it is. A size stays true however you read it, and it compares from one day to the next. Six whole days (24h briefs, 2026-10-01 to 10-15) came to 667–981 lines and 160–238 pictures.

**Without `--keep`** the brief is the whole day: the summaries keep 25% of the regular posts' words (`--compression`, default 0.25: `DEFAULT_COMPRESSION` in `xmd/summary/chunk.py`), everything else is shown whole. Most of a brief is not the summaries: on 2026-09-29, image tweets were two thirds of it and priority tweets a fifth, so lowering the compression from 0.25 to 0.10 saves about a thirtieth. The compression is the weak lever, the pictures are the strong one.

**With `--keep PCT`** the brief keeps that share of the whole day (`30` or `30%`, from 1 to 100; `100` cuts nothing). To cut it, a brief is weighed as its lines plus 2.7 lines a picture (`PICTURE_LINES` in `xmd/summary/brief.py`): the weight a picture had in the old reading time (4 seconds at 40 lines a minute), so a share compares with the minutes it replaces. On the six whole days above (weighed 1,094 to 1,616, about 1,330 on a typical day):

| Before | Now | Old minutes it gives: light / typical / busy day |
| --- | --- | --- |
| `--time 5` | `--keep 15` | ~4 / ~5 / ~6 |
| `--time 10` | `--keep 30` | ~8 / ~10 / ~12 |
| `--time 20` | `--keep 60` | ~16 / ~20 / ~24 |

A share follows the day: a light day gives a shorter brief, a busy one a longer one, where minutes gave the same length every day.

The share is spent in this order, each part taking from what the ones above leave:

| | Part | Rule | Decided |
| --- | --- | --- | --- |
| 1 | Header, trending, section headings, **In short** | Always shown. | |
| 2 | Priority tweets | In full, unless that takes more than half of what is kept, or the brief can't fit otherwise: then one line each, the full tweet behind its link. | when assembled |
| 3 | Summaries | Compression 0.25, unless they would take more than half of what is kept, or more than 1 and 2 leave: then the highest compression at which they don't, never under 0.10. | before the model runs |
| 4 | Image tweets | What is left. Half of it shows the first ones whole with their pictures, the rest gives the next ones a line (🖼), and the others are listed as links. They take turns across groups (a `high` group gets three times the share of a `low` one of the same size) and across sources, so one prolific account can't take them all. | when assembled |

So a share a little under the whole day costs you pictures only; the summaries get thinner only when they alone would crowd the brief.

**How the whole day is measured.** Twice, each time where what it needs is known:

- `run_system.py`, before the model runs, lays the brief out without its summaries and adds them at 83% of the most the model may write (`SUMMARY_FILL` in `xmd/summary/budget.py`: replies came to 77–89% of it on three real runs). The share of that is the target. To stay under it, the summaries are then counted at the most. It saves this estimate with the run.
- `assemble_brief.py` measures the brief as written, translations included, and takes the share of that. When the run lowered the compression to fit, its summaries are shorter than the whole day's would be, so it takes the run's estimate instead.

`run_system.py` prints the split before it calls the model (numbers for illustration):

```text
keep 40%: the whole day weighs ~1000 lines (pictures counted as lines), so ~400 to keep. So:
  summaries        ~200 at most (20% of the day), compression 0.21 (lowered from 0.25 to fit half of it)
  priority tweets  ~88, in full
  image tweets     ~52 of the ~696 they take whole, plus what the summaries leave unused: pictures first, then a line each, then links
  the summaries are sized now; the priority and image tweets are cut when the brief is assembled
```

"At most" because the summaries don't exist yet: they are counted as the longest the model may write. `assemble_brief.py` then measures the brief as written, gives what is left to the image tweets, and prints what it did (`keep 40%: N of M image tweets keep their pictures, K get a line, the rest a link`). The header of the brief says the same: `~430 lines · 20 pictures · kept 40%: N of M image tweets with pictures`.

**Which command does what:**

| You type | Summaries | Priority and image tweets |
| --- | --- | --- |
| `run_headless.py --24h` or `make_brief.py --24h` | compression 0.25 | whole: the brief is the whole day |
| the same with `--keep 30` | sized for 30% (rule 3) | cut to 30% (rules 2 and 4) |
| `run_system.py --keep 30`, then `assemble_brief.py` | the same, by hand | the same: the run remembers its share |
| `assemble_brief.py --keep 30` on a run you already have | unchanged, no model call | re-cut to 30% |
| `run_system.py --compression 0.15`, then `assemble_brief.py --keep 30` | the compression you chose | cut to 30% of the brief as written |
| `run_system.py --keep 30 --dry-run` | prints the split and the compression, calls no model | |

A share smaller than the barest brief (summaries at 0.10, trending, a line per priority tweet, links for the images) gives that brief, and `assemble_brief.py` says what share of the day it is. `--time` is gone: typed anyway, it says to use `--keep`. A run saved before, with `--time`, is still re-cut to its minutes (at 40 lines a minute) when assembled again.

## Scripts reference

Every script also takes `--help` for its full flag list. Flags several scripts share:

- `--base-url URL` (default `$XMD_LLM_BASE_URL`, else `http://127.0.0.1:1234/v1`) / `--api-key KEY` (default `$XMD_LLM_API_KEY`): the OpenAI-compatible server. Prefer the env var over typing a key on the command line — it stays out of your shell history. `--model` defaults to `$XMD_LLM_MODEL` the same way.
- `--extra-body JSON` (default `$XMD_LLM_EXTRA_BODY`; `make_brief.py`, `run_system.py`, `smoke_engine.py`): a JSON object of fields added to every request as they are, for what one provider wants and no other, such as a hosted model's own switch for thinking ([remote.md](remote.md) has Venice's). The run remembers it, so `assemble_brief.py` sends the same.
- `--digests-dir DIR` (default `digests`) / `--config PATH` (default `sources.yaml`).

### `extras/run_headless.py` — the laptop's daily command, with LM Studio

Kept in `extras/` (optional tools, not on the VPS path). Drives LM Studio's own `lms` CLI (server start/stop, model load/unload) around `make_brief.py`, so the GUI never opens. Only stops what it started; teardown runs even on failure or Ctrl+C.

| Flag | Default | What it does |
| --- | --- | --- |
| `--24h` / `--since-last-run` | required | Same as `make_brief.py`, below — and every other `make_brief.py` flag works here too. |
| `--smoke` | off | Run `smoke_engine.py` instead of a real brief: ~1 minute sanity check. |
| `--model NAME` | `qwen/qwen3.5-9b` | Model id for `lms load` and the pipeline. |
| `--gpu` | unset | `lms load --gpu` (`0`-`1`, `off`, `max`); left unset to keep the GPU offload already tuned in LM Studio. |
| `--port N` | `1234` | LM Studio's server port. |
| `--ttl SECONDS` | `1800` | Auto-unload if the script itself dies mid-run. |
| `--lms-path PATH` | on `PATH` | Where `lms` lives, if not on `PATH`. |

### `make_brief.py`

Fetch, digest, summarize and assemble in one go. Stops before fetching if LM Studio's server never comes up, if no model fits, or if the model doesn't answer, so the since-run window isn't used up for nothing. Exit code 1 when a chunk failed (the brief is still written, with those posts as one-liners).

| Flag | Default | What it does |
| --- | --- | --- |
| `--24h` / `--since-last-run` | required, mutually exclusive | The window the brief covers. |
| `--model NAME` | `qwen/qwen3.5-9b` | Model id, or part of one. |
| `--keep PCT` | unset: the whole day | Keep this share of the whole day, `30` or `30%` (see [Brief size](#brief-size)). |
| `--no-fetch` | off | Skip the fetch: the store is fresh already. |
| `--wait SECONDS` | `900` | How long to wait for LM Studio's server to come up; `0` fails at once if it's down. |

### `run_system.py`

Chunks the newest export, sends each chunk to the model, saves the raw replies under `digests/.runs/<label>/`. Needs the server up and the model loaded (see [Manual, step by step](#manual-step-by-step)). No window flag: the window is whatever the newest `xmd digest` covered, or pass `--export`.

| Flag | Default | What it does |
| --- | --- | --- |
| `--model NAME` | the server's only model | Model id, or part of one. |
| `--keep PCT` | unset | Size the summaries for a share of the whole day: compression 0.25 unless they would take more than half of it (see [Brief size](#brief-size)). `assemble_brief.py` then cuts priority and image tweets to it. |
| `--compression RATIO` | `0.25` | Or set it yourself: share of the regular posts' words the summaries keep, `0.25` or `25%`. Not with `--keep`. |
| `--dry-run` | off | Print the chunk plan (sizes, item limits, word targets) and stop; no model call. |
| `--only ID,ID` | all chunks | Run only these chunks, e.g. `regular-01,recap-03`. |
| `--stats` | off | Print the chunk plan, per-chunk progress, token counts, chars-per-token, and the full `run_stats.py` table (always available on demand: see below). |
| `--export PATH` | newest in `digests/.export/` | The export `.txt` to summarize. |

### `assemble_brief.py`

Checks a run's summaries and writes `digests/<date>-<hour>-<window>-X-brief.md`. Asks the model once per section for its **In short** line (and, with `language:` set, translates), cached in the run's folder, so re-assembling is free. The server must still be up for those calls: with it down, the brief is written without them. It never replaces an earlier brief: a name already taken gets a number. A run made with `--keep` is cut to it (see [Brief size](#brief-size)).

| Flag | Default | What it does |
| --- | --- | --- |
| `--run LABEL` | newest in `digests/.runs/` | Which run to assemble. |
| `--keep PCT` | the run's own `--keep` | Keep this share of the whole day; any run can be re-cut this way. A run made before `--keep` existed is cut to its old minutes, converted. |
| `--out PATH` | `digests/<date>-<hour>-<window>[-keep<N>]-X-brief.md` | Where to write the brief (a path given here is used as is). |
| `--no-summaries` | off | Skip the section summaries: no model call. |
| `--no-translate` | off | Show every tweet as posted, whatever `language:` says. |
| `--refresh` | off | Ask the model again even where an answer is cached. |

### Stats and model evaluation

`run_stats.py` and `freeze_export.py` live in `extras/` with `check_ai_spammers.py`: kept, not on the daily path ([extras/README.md](../extras/README.md)).

- **`run_stats.py`** — per-chunk counts for a run: items, cited numbers that are real, coverage, repeats. Numbers only, safe to paste. `--run LABEL`, `--show-unsupported` (also lists items with a figure no cited post contains — prints tweet text, for your eyes only).
- **`smoke_engine.py`** — checks a model with synthetic posts only: does it answer, does it honour a JSON schema and the item bounds a real chunk sends, how long does one full chunk take. `--list` (print the server's models and exit), `--model NAME`. To try another model: `--list`, then `--model NAME`, then `run_system.py --model NAME --dry-run --only regular-01`.
- **`freeze_export.py`** — rebuilds a fixed past window from the database, for reproducible comparisons; not part of the daily workflow. `--from TIME --to TIME` (required, UTC), `--fetched-by TIME`.

## The settings page

`xmd serve` (after `pip install -e '.[ui]'`) serves one page on `127.0.0.1:8787` and prints a one-time link to open it, `XMD-UI-LOGIN http://127.0.0.1:8787/login?token=...`. The page shows:

- **Top right:** where the page's state comes from (the VPS, read-only, or this machine), a clock (🕒 18:20 Paris, the time the page was made), a refresh button, and the keys, folded. Every time on the page is on that clock: `timezone:` in `sources.yaml`, the one the briefs are named on, Europe/Paris when unset.
- **The briefs** (one bar): the newest **X**, **RSS** and **YouTube** brief, each with its time, size line and a **Read** button that opens it as a page of its own (`/brief/x`, `/brief/feeds`, `/brief/youtube`; on the VPS view, as the last refresh brought them); when the systemd timer runs next (`systemctl show xmd-brief.timer`), whether a brief is being made, the newest brief and its size line; **Run now** (`deploy/brief.sh 24h` or `since`, in the background); and, for a time you type, the root one-liner that moves the timer (the page never gets root).
- **X:** the last fetch and what it could not do, and who you follow: add a handle to a group, or remove one. In X, Feeds and YouTube, each `## group` of the list is a sub-section, folded until clicked.
- **Feeds** (YouTube channels are listed under YouTube, even those still in `rss.md`; a feed or channel with no `## group` is listed under its kind, Website, Substack or YouTube): each feed's last fetch, failure or move; subscribe by a site's address (the feed behind it is found as `xmd feeds add` does), remove, **Fetch & make their briefs now** (`xmd feeds brief`).
- **Keys** (folded in the top right corner): whether each key is set in `.env`, the environment or `sources.yaml`, never what it is. Only the key of the X backend in use is listed. Keys are never edited on this page.

An edit adds or removes one line of `x.md`, `rss.md` or `yt.md` and leaves every other byte as it was (comments, order, line ends); options such as `priority:high` stay a matter for the file itself. It is refused if the list changed since the page was loaded, and while a brief is being made; the list before it is copied to `sources/.backup/` (the last 30 kept).

**Whose state.** A line at the top says which machine the page shows, with a **Refresh** button.

- **The VPS** (the default; set up in [step 3.7](remote-setup.md#37-the-laptops-view-of-the-vps)): the page asks the VPS over SSH when it starts and each time you press **Refresh**, never by itself, and shows its last fetch and problems, who it follows, its feeds, its newest brief and next run, and its keys (set or not). It is **read-only**: no form changes anything, and a change posted anyway is refused. Lists and briefs are changed on the VPS's own page (`open-settings-ui` on the phone). If a refresh fails (no network, key refused, 30 seconds without an answer), the page keeps the last answer, with the time it came, and says why in red; it never shows this machine's data in its place. Before step 3.7 is done, the page only says that, and how to get this machine's state instead.
- **This machine** (`xmd serve --local`): what this machine fetched and made, with every form. On a machine with no brief timer (the laptop), the line says so: the briefs the VPS makes are not in it. The phone's page is this mode on the VPS (`ui-entry.sh` runs `xmd serve --local`).

It answers only on 127.0.0.1, only for the Host `127.0.0.1:8787` or `localhost:8787`, only after the one-time link (valid once, for 10 minutes), and takes a form only from its own page with its session's token. It runs no JavaScript at all (its Content-Security-Policy allows none) and loads nothing from elsewhere. It stops when its input closes (the SSH session ended), after 30 minutes unused, or after 4 hours (`xmd/web/serve.py`). From the phone: the `open-settings-ui` button ([docs/remote-setup.md](remote-setup.md)).

## Troubleshooting

| You see | Cause and fix |
| --- | --- |
| `warm-up failed ... spent its tokens thinking`, or empty replies | Turn off thinking ([LM Studio setup](../README.md#lm-studio-setup)), then reload the model. |
| `WARNING ... context window is probably too small` | Raise the context length to 8192 or more in the model's load settings. |
| `cannot reach the server` | The server isn't running: `run_headless.py` stops it when it's done, and the other scripts never start it. Start it in LM Studio (Developer tab) or with `lms server start --port 1234 --bind 127.0.0.1` then `lms load qwen/qwen3.5-9b --context-length 8192` (see [Manual, step by step](#manual-step-by-step)), or pass `--base-url` if it runs elsewhere. |
| `lms (LM Studio's CLI) is not on PATH` (`run_headless.py`) | Run the LM Studio desktop app at least once, or pass `--lms-path`. |
| `section summary ...: skipped` | The server was down at assemble time: start it and run `assemble_brief.py` again; cached answers aren't asked twice. |
| chunks FAILED "too thin" or "hit the token cap" | The model can't follow the format: try another model; look at `run_stats.py`. |
| `no export in digests/.export` | Run `xmd digest` first. |
| `feeds: ... 1 failed`, or `*Feeds not fetched: ...*` at the end of the block | `xmd feeds list` says why. `HTTP 403` from a VPS: some sites turn away data-center addresses; `not a feed (text/html from https://...), and no feed found behind it`: what answered is a page with neither a feed nor post links; from a VPS often a bot check: the same address fetched from another machine tells. A feed that `moved` names its new address: put it in `rss.md`. |
| `a brief is being made: try again in a few minutes` | `xmd feeds` and the settings page never write while a brief runs: wait for it to end. |
| `the UI is already open in another session` | Port 8787 is taken, by another `xmd serve` most likely: close that session first. |
| `unknown option 'hgih' on group ...` (or `on @handle`), `unknown value ...` | A typo in `sources/x.md`: the message lists what that line can take. Not caught: a mistyped variable right after the handle on a line with no `name:`, which is read as the display name, the old way (`xmd sources` shows it). |

## Layout and development

```text
xmd/        the tool. cli.py: the `xmd` command.
  core/       models, config, store, tiers: what everything else shares.
  ingest/     fetcher, filters, and adapters/: the X APIs.
  digest/     render, trending, export: the digests.
  summary/    the model side: chunk, prompt, engine, runner; verify, topics, sections, brief.
  feeds/      the feeds of sources/rss.md and yt.md: config, net (the address guard), fetch, parse, store (feeds.db), announce, discover, opml, cli.
  web/        `xmd serve`, the settings page: app, security, status, sources_edit, serve, templates/.
prompts/    brief.md (chunk prompt), section.md (section-summary prompt), detect.md and translate.md (languages)
scripts/    the daily pipeline: make_brief.py, run_system.py, assemble_brief.py, smoke_engine.py
extras/     optional tools, kept but ready to drop: run_headless.py (LM Studio), run_stats.py, freeze_export.py, check_ai_spammers.py
deploy/     running without the laptop: brief.sh (the entry point), env.example, vps/ (timer, SSH entry), termux/ (phone: buttons, its own env.example)
docs/       usage.md: this page. digest-summary.md: the brief's changelog, design and next optimization routes. remote.md and remote-setup.md: the VPS and the phone
tests/      pytest, in the same folders as xmd/ (test_cli.py at the top)
```

A package may import from those above it in that list and never from below: `core` imports nothing, `ingest` and `digest` import `core`, `summary` imports `digest` and `core`, `feeds` imports `core`, `digest` and `ingest`'s keyword filter, `web` imports `feeds` and the rest, `cli.py` imports all.

Another source is an adapter module with `fetch(source, api_key, max_items, **kwargs) -> list[FeedItem]`. `xmd/ingest/fetcher.py` picks the X backend from `config.x_backend` (`x.backend` in `sources.yaml`); `Source.type` is a fixed `"twitterapi"` that nothing reads yet, so a new platform means a new branch in `fetch_all` there.

```bash
pip install -e ".[dev,ui]"
python -m pytest
```
