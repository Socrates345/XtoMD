"""What a feeds or YouTube brief says (xmd/feeds/briefs.py): its "New to read" (or "New to watch") block, and the
Read later fragment beside it.

Both are written from anyone's text, so both go through the same two filters. Escaping (xmd/digest/render.py): a
title can't open a link, a tag or a heading. The vault gate (xmd/core/gate.py): a title, subtitle or name holding one
of its patterns is withheld, because one such word would get the whole brief quarantined; a link holding one is not
written at all. Nothing is disguised to get past the gate.

Block, one line per post, grouped as rss.md groups them (priority feeds first in each group):

    ## 📰 New to read — 2
    - [Why rates stay high](https://example.substack.com/p/why-rates) — Example Econ · The Fed's next move…
    - [Release 2.0](https://blog.example.org/release-2) — Example Blog

A YouTube channel's video has its thumbnail under its line (the block only, never the fragment):

    - [A video](https://www.youtube.com/watch?v=abcdefghijk) — Example Channel
      ![](https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg)

Fragment (`<brief>-readlater.md`), one task per post, which the phone's gate appends to Read later.md:

    - [ ] [Why rates stay high](https://example.substack.com/p/why-rates) — Example Econ · 2026-12-09
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

from ..core.gate import blocked
from ..core.urls import md_target, web_link
from ..digest.render import _inline
from ..ingest.filters import mentions
from .config import Feed, platform_of

HEADING = "## 📰 New to read"  # the feeds brief's block (deploy/brief.sh counts its posts from it)
PER_FEED = 10  # lines one feed may take in the block; the rest are counted ("… and 4 more"), and still queued
IN_BLOCK = 100  # lines the block may take in all
IN_FRAGMENT = 300  # tasks one fragment may carry
WITHHELD = "title withheld (blocked pattern)"
_VIDEO = re.compile(r"https?://(?:(?:www\.|m\.)?youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|live/)|youtu\.be/)"
                    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")


@dataclass
class Announcement:
    block: list[str] = field(default_factory=list)  # markdown lines for the top of the brief ([] = nothing to say)
    fragment: list[str] = field(default_factory=list)  # Read later tasks ([] = no fragment)
    announced: list[int] = field(default_factory=list)  # entry ids to mark once the brief is written
    queued: list[int] = field(default_factory=list)  # entry ids the fragment carries
    shown: int = 0  # posts the block lists or counts
    sources: int = 0  # feeds (or channels) those posts come from


def _host(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def _handle(feed: Feed) -> str:
    """A YouTube channel's @name, from the address listed: its site alone would not say which channel it is."""
    path = unquote(urlsplit(feed.url).path)
    return path[1:] if platform_of(feed.url) == "youtube" and path.startswith("/@") else ""


def _source(feed: Feed, feed_title: str, feed_url: str) -> str:
    """The name a post is credited to: `name:` in rss.md, else the feed's own title, else its channel's @name or
    its site; escaped, and never one the gate would refuse."""
    for name in (feed.name, feed_title, _handle(feed), _host(feed_url)):
        if name and not blocked(name):
            return _inline(name, 80)
    return "a feed"


def _thumbnail(link: str) -> str:
    """The picture of the video at `link`, "" if it is no YouTube video. Made from the video's id alone, never taken
    from the feed, so it can only be YouTube's own; mqdefault (320x180) is the size every video has without bars."""
    m = _VIDEO.match(link)
    return f"https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg" if m else ""


def _title(text: str) -> str:
    return WITHHELD if blocked(text) else _inline(text, 200) or "untitled"


def _subtitle(text: str) -> str:
    return "" if not text or blocked(text) else _inline(text, 0)


def _date(row, tz: ZoneInfo) -> str:
    when = row["published"] or row["first_seen"]
    return datetime.fromisoformat(when).astimezone(tz).date().isoformat()


def _problems(feeds: list[Feed], rows: dict) -> list[str]:
    """One line on the feeds whose last fetch failed or that moved: names and our own words only."""
    failing, moved, waiting = [], [], 0
    for feed in feeds:
        row = rows.get(feed.url)
        if row is None:
            continue
        if not row["last_fetch_at"]:
            waiting += 1
            continue
        name = _source(feed, row["title"], feed.url)
        if row["last_status"] == "error":
            failing.append(f"{name} ({_inline(row['last_error'], 40)})")
        if row["moved_to"] and (host := _host(row["moved_to"])) and not blocked(row["moved_to"]):
            moved.append(f"{name} → {_inline(host, 80)}")
    said = []
    if failing:
        said.append("not fetched: " + ", ".join(failing))
    if waiting:
        said.append(f"waiting for their first fetch: {waiting}")
    if moved:
        said.append("moved, update its address in rss.md: " + ", ".join(moved))
    return [f"*Feeds {' · '.join(said)}*"] if said else []


def prepare(pending: list, feeds: list[Feed], feed_rows: dict, tz: ZoneInfo, heading: str = HEADING) -> Announcement:
    """The block (under `heading`) and the fragment for the posts in `pending` (FeedStore.pending()) of `feeds`.
    A post of a feed not in `feeds` waits: one no longer listed is announced if it comes back, forgotten otherwise;
    one of the other brief's kind (briefs.py gives each its own feeds) is left to that brief."""
    out = Announcement()
    order = {f.url: k for k, f in enumerate(feeds)}
    by_url = {f.url: f for f in feeds}
    groups = list(dict.fromkeys(f.group for f in feeds))
    seen_links: set[str] = set()
    picked: dict[str, list] = {}  # feed url -> its posts to show, in the order they were first seen
    for row in sorted((r for r in pending if r["feed_url"] in by_url), key=lambda r: order[r["feed_url"]]):
        feed = by_url[row["feed_url"]]
        out.announced.append(row["id"])  # shown, filtered out or a duplicate: either way, said once
        if (feed.only and not mentions([row["title"], row["subtitle"]], feed.only)) or \
                (feed.hide and mentions([row["title"], row["subtitle"]], feed.hide)):
            continue
        if row["canonical_url"]:
            if row["canonical_url"] in seen_links:  # the same post in two feeds: the first listed has it
                continue
            seen_links.add(row["canonical_url"])
        picked.setdefault(feed.url, []).append(row)

    lines: list[str] = []
    for group in groups:
        in_group = [f for f in feeds if f.group == group and f.url in picked]
        in_group.sort(key=lambda f: (not f.priority, order[f.url]))
        group_lines: list[str] = []
        for feed in in_group:
            rows = picked[feed.url]
            source = _source(feed, rows[0]["feed_title"], feed.url)
            listed = 0
            for row in rows:
                link = web_link(row["url"]) if row["url"] and not blocked(row["url"]) else None
                title = _title(row["title"])
                subtitle = _subtitle(row["subtitle"])
                if listed < PER_FEED and len(lines) + len(group_lines) < IN_BLOCK:
                    head = f"[{title}]({md_target(link)})" if link else f"{title} (link withheld)"
                    line = f"- {head} — {source}" + (f" · {subtitle}" if subtitle else "")
                    if not blocked(line):  # a last look, in case escaping ever produced a pattern
                        picture = _thumbnail(link) if link and platform_of(feed.url) == "youtube" else ""
                        group_lines.append(line + (f"\n  ![]({picture})" if picture else ""))  # one item: one post
                        listed += 1
                if feed.readlater and link and title != WITHHELD and len(out.fragment) < IN_FRAGMENT:
                    task = f"- [ ] [{title}]({md_target(link)}) — {source} · {_date(row, tz)}"
                    if not blocked(task):
                        out.fragment.append(task)
                        out.queued.append(row["id"])
            out.shown += len(rows)
            out.sources += 1
            if len(rows) > listed:
                group_lines.append(f"- … and {len(rows) - listed} more from {source}"
                                   + (" (in Read later)" if feed.readlater else ""))
        if group_lines:
            if group:
                lines.append(f"**{_inline(group, 80)}**")
            lines += group_lines
    problems = _problems(feeds, feed_rows)
    if out.shown or problems:
        out.block = [f"{heading} — {out.shown}" if out.shown else f"{heading} — nothing new", ""] + lines
        if problems:
            out.block += ([""] if lines else []) + problems
    return out
