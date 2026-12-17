<div align="center">

# X to MD

**Stop doom scrolling. Get a daily brief for X, one for your feeds and one for YouTube.**

![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)
![LLM](https://img.shields.io/badge/LLM-LM%20Studio%20or%20Venice-6E56CF)
![Feeds](https://img.shields.io/badge/feeds-Substack%20%C2%B7%20RSS%20%C2%B7%20YouTube-F26522?logo=rss&logoColor=white)
![Markdown](https://img.shields.io/badge/output-markdown-7C3AED?logo=obsidian&logoColor=white)
![VPS to phone](https://img.shields.io/badge/runs%20on-laptop%20or%20VPS%20%E2%86%92%20phone-0EA5E9)
![MIT](https://img.shields.io/badge/license-MIT-green)

</div>

XMD fetches tweets through a paid API (no X account needed), sorts them by your rules, has a model summarize them, and writes a Markdown brief.
New posts from your Substacks and blogs, and new YouTube videos, get two briefs of their own, and are added to a `Read later.md` note.
It runs on your laptop, or on a small VPS that sends the brief to your phone every day.

```mermaid
flowchart LR
    A["sources/x.md"] --> B["fetch tweets"] --> D["LLM summary"] --> F["X brief"]
    R["sources/rss.md, yt.md"] --> G["fetch feeds"] -->|"new posts, no LLM"| N["feeds brief"]
    G -->|"new videos, no LLM"| Y["YouTube brief"]
    G --> L["Read later.md"]
```

## What a brief looks like

```markdown
# X brief — 2026-10-15
**~900 lines · 231 pictures**

## ★ Priority
#### Frank Wire · 07:12 UTC
ACME confirms the Globex deal will close in Q1.

## Trending
- ×4 @alice · @dave · @erin · @gina — ACME and Globex agree to merge

## X / business
- 🔥 ACME and Globex agree to merge — All-stock deal, closing in Q1. (@alice · @dave +2)
```

And beside it, `…-feeds-brief.md` (and `…-youtube-brief.md`, `## 📺 New to watch`):

```markdown
# Feeds brief — 2026-10-15
**1 new from 1 feed**

## 📰 New to read — 1
- [Why rates stay high](https://example.substack.com/p/why-rates) — Example Econ · The Fed's next move
```

- **Your rules, no algorithm.** Priority accounts in full, a level per group, chatty groups as a few themes.
- **Sourced.** Every bullet links the tweets it comes from; invented citations are dropped.
- **Sized.** `--keep 30` keeps 30% of the day.
- **Private.** On the laptop the model is your own GPU. Feeds are read straight from their sites.

## Daily usage

```powershell
. .\.venv\Scripts\Activate.ps1
xmd serve
```

## Setup on the laptop

You need Python 3.10+, [LM Studio](https://lmstudio.ai) and a key from [tweetapi.com](https://tweetapi.com) or [twitterapi.io](https://twitterapi.io).

```powershell
python -m venv .venv
. .\.venv\Scripts\Activate.ps1
pip install -e .
cp sources.example.yaml sources.yaml    # your X backend and its key
cp -r sources.example sources           # your accounts in x.md, your feeds in rss.md, channels in yt.md
```

### LM Studio setup

Download `qwen/qwen3.5-9b`, untick **Thinking** (otherwise replies come back empty), set the context length to 8192 or more, then check it with `python extras\run_headless.py --smoke`.

## Daily use

```powershell
python extras\run_headless.py --24h
```

Writes `digests/<date>-<hour>-24h-X-brief.md`. `--keep 30` makes it shorter, `--since-last-run` covers only what is new since the last brief.

## What you follow

`sources/x.md`, one handle per line, `## group` headers for sections:

```text
alice

## finance | level:high
NewsFrank | name:Frank Wire | priority:high
```

`sources/rss.md`, one feed per line:

```text
substack:example
https://blog.example.org/feed.xml
```

`sources/yt.md`, one YouTube channel per line:

```text
@channel_name
```

`xmd feeds add https://blog.example.org` finds a site's feed for you, and for a site with none, `--page /Post/` watches its page for new links; `xmd feeds import-opml file.opml` imports from Feedly or another reader. All options: [docs/usage.md](docs/usage.md#config).

## Settings page

A local web page to see the last fetch and the next brief, start a brief, and follow or unfollow accounts and feeds. It is not hosted anywhere: it runs only while you start it.

- **On the laptop:**

  ```powershell
  pip install -e ".[ui]"
  xmd serve
  ```

  Open the link it prints (`http://127.0.0.1:8787/login?token=...`, valid once for 10 minutes). Ctrl+C stops it. It shows the VPS's state, read-only, with a **Refresh** button ([setup](docs/remote-setup.md#37-the-laptops-view-of-the-vps)); `xmd serve --local` shows the laptop's own.
- **On the phone:** tap the `open-settings-ui` button. It starts the page on the VPS and opens it in the browser; closing the Termux session stops it. Setup: [docs/remote-setup.md](docs/remote-setup.md#36-the-settings-page).

## VPS to phone

A small VPS makes the brief every day with Qwen 3.5 on Venice, [ntfy](https://ntfy.sh) tells your phone, and Termux buttons download it into your Obsidian vault, where new feed posts are added to `Read later.md`. The phone's SSH keys can only ask for, download or open the settings page, nothing else. Setup takes about an hour: [docs/remote-setup.md](docs/remote-setup.md).

## Read later

```powershell
python readlater\summarize.py
```

Summarizes the unticked links in `Read later.md` (or `readlater\links.md`) into one summary file: X posts, threads, Articles and web pages. Links already summarized are skipped. Setup: [readlater/README.md](readlater/README.md).

## Docs

| | |
| --- | --- |
| [Usage](docs/usage.md) | Commands, settings, feeds, the settings page, the brief, troubleshooting |
| [VPS to phone](docs/remote.md) | How the daily run, the phone buttons and the vault work ([setup](docs/remote-setup.md)) |
| [Read later](readlater/README.md) | Summaries of saved posts and pages |
| [Design and changelog](docs/digest-summary.md) | How the brief is built, and why |
| [Extras](extras/README.md) | Tools kept aside |

## Sources

- **X backends:** [tweetapi.com](https://tweetapi.com) · [twitterapi.io](https://twitterapi.io)
- **Models:** [LM Studio](https://lmstudio.ai) with [Qwen](https://github.com/QwenLM) 3.5 9B · [Venice.ai](https://venice.ai) with Qwen 3.5 35B-A3B
- **Libraries:** [httpx](https://www.python-httpx.org) · [PyYAML](https://pyyaml.org) · [feedparser](https://github.com/kurtmckee/feedparser) · [defusedxml](https://github.com/tiran/defusedxml) · [Starlette](https://www.starlette.io) · [Uvicorn](https://www.uvicorn.org) · [Jinja](https://jinja.palletsprojects.com) · [Defuddle](https://github.com/kepano/defuddle)
- **Phone and vault:** [Termux](https://termux.dev) · [Termux:Widget](https://github.com/termux/termux-widget) · [ntfy](https://ntfy.sh) · [Obsidian](https://obsidian.md)
- **Feed readers studied** (no code reused): [RSSHub](https://github.com/DIYgod/RSSHub) · [Miniflux](https://miniflux.app) · [FreshRSS](https://freshrss.org) · [yarr](https://github.com/nkanaev/yarr) · [reader](https://github.com/lemon24/reader) · RSS4.0 (this project's archived predecessor)

## License

[MIT](LICENSE)
