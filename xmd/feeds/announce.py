"""What a feeds or YouTube brief says (xmd/feeds/briefs.py): its "New to read" (or "New to watch") block, a list of
tasks to tick once read or watched.

It is written from anyone's text, so it goes through two filters. Escaping (xmd/digest/render.py): a title can't open
a link, a tag or a heading. The vault gate (xmd/core/gate.py): a title, subtitle or name holding one of its patterns
is withheld, because one such word would get the whole brief quarantined; a link holding one is not written at all.
Nothing is disguised to get past the gate.

Block, one task per post, grouped as rss.md groups them (priority feeds first in each group):

    ## 📰 New to read — 2
    - [ ] [Why rates stay high](https://example.substack.com/p/why-rates) — Example Econ · The Fed's next move…
    - [ ] [Release 2.0](https://blog.example.org/release-2) — Example Blog

A YouTube channel's video is no task but a paragraph, a blank line around it, its thumbnail above its text (`|400` is
Obsidian's way to give a picture's width):

    ![|400](https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg)
    [A video](https://www.youtube.com/watch?v=abcdefghijk) — Example Channel · What it is about…
    [Invidious](https://redirect.invidious.io/watch?v=abcdefghijk)

The Invidious link is the same video by its id, on the project's own page that lets the reader pick an instance
(INVIDIOUS). Nothing is asked of it until the link is opened.

A channel that posts more than THUMBNAILS_A_DAY videos in a day has only that many with their thumbnail; the rest of
that day are links in one more paragraph. A day's videos that are tracks of one album (YouTube's own "Provided to YouTube
by" art tracks, or titles sharing the album's name and a music word) are one paragraph: the album, one cover, its tracks:

    ![|400](https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg)
    💿 **An Album** — Example Artist · 12 tracks
    [First song](https://www.youtube.com/watch?v=abcdefghijk) · [Second song](https://www.youtube.com/watch?v=…)
    Invidious: [1](https://redirect.invidious.io/watch?v=abcdefghijk) · [2](…)

    **Example Channel** · 4 more that day
    [Fourth video](https://www.youtube.com/watch?v=…) · [Fifth video](https://www.youtube.com/watch?v=…)
    Invidious: [1](…) · [2](…)

YouTube Shorts (told by their link, youtube.com/shorts/…) come last, after every group's videos, under
`### 🎬 Shorts — N`.

A feed or group marked `readlater:off` has its posts listed without a box. One marked
`recap:on` (a feed's own line in rss.md) is summed up by the model (recap.py): a few items, each linking the posts it
draws on. A post no item covers is listed by its title, and without a model every post is:

    - **Example News** · 4 new, summed up
      - **Two firewalls under attack** — Example and Sample products are exploited; fixes are out. [1](…) · [2](…)
      - [A title no item covers](https://news.example.org/3)

A subtitle that is only an aggregator's "Comments" link says nothing about the post and is left out (parse.py).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

from ..core.gate import blocked
from ..core.urls import md_target, web_link
from ..digest.render import _inline
from ..ingest.filters import mentions
from .config import Feed, platform_of
from .parse import boilerplate
from .recap import Recap

HEADING = "## 📰 New to read"  # the RSS brief's block (deploy/brief.sh counts its posts from it)
IN_BLOCK = 300  # posts one brief may list; the rest are not marked as said, so the next brief has them
WITHHELD = "title withheld (blocked pattern)"
SHORTS = "### 🎬 Shorts"  # the YouTube brief's last part
THUMBNAIL_WIDTH = 400  # pixels a thumbnail is shown at in Obsidian (the picture itself is 320 wide)
THUMBNAILS_A_DAY = 3  # videos of one channel shown with their picture per day; the rest of the day: links on one line
RECAP_TITLE = 120  # characters of a title in a `recap:on` feed's list
INVIDIOUS = "https://redirect.invidious.io"  # where a video's second link goes; an instance's address works too
ALBUM_TRACKS = 3  # one channel's videos of a day that make an album, at least
_VIDEO = re.compile(r"https?://(?:(?:www\.|m\.)?youtube\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|live/)|youtu\.be/)"
                    r"([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")

_SHORT = re.compile(r"https?://(?:(?:www|m)\.)?youtube\.com/shorts/", re.I)


@dataclass
class Announcement:
    block: list[str] = field(default_factory=list)  # markdown lines for the top of the brief ([] = nothing to say)
    announced: list[int] = field(default_factory=list)  # entry ids to mark once the brief is written
    shown: int = 0  # posts the block lists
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
    """The picture of the video at `link`, as markdown, "" if it is no YouTube video. Made from the video's id alone, never taken
    from the feed, so it can only be YouTube's own; mqdefault (320x180) is the size every video has without bars."""
    m = _VIDEO.match(link)
    return f"![|{THUMBNAIL_WIDTH}](https://i.ytimg.com/vi/{m.group(1)}/mqdefault.jpg)" if m else ""


def _invidious(row) -> str:
    """The video's address on Invidious, made from its YouTube id alone, "" if its link is no YouTube video."""
    m = _VIDEO.match(_link(row) or "")
    return f"{INVIDIOUS}/watch?v={m.group(1)}" if m else ""


def _title(text: str, limit: int = 200) -> str:
    return WITHHELD if blocked(text) else _inline(text, limit) or "untitled"


def _subtitle(text: str) -> str:
    return "" if not text or blocked(text) or boilerplate(text) else _inline(text, 0)


def _link(row) -> str | None:
    return web_link(row["url"]) if row["url"] and not blocked(row["url"]) else None


def _head(row, limit: int = 200, title: str | None = None) -> str:
    """A post's title as a link to it (`title`: other words than its own, already plain)."""
    link = _link(row)
    words = _title(row["title"] if title is None else title, limit)
    return f"[{words}]({md_target(link)})" if link else f"{words} (link withheld)"


def _links_item(first: str, heads: list[str], rows: list) -> str:
    """A paragraph whose first line is `first` and whose videos (`rows`) are links on the line under it (`heads`), then
    their Invidious links, numbered in the same order; withheld if any part of it would trip the gate."""
    line = f"{first}\n{' · '.join(heads)}"
    if copies := [f"[{n}]({url})" for n, row in enumerate(rows, 1) if (url := _invidious(row))]:
        line += f"\nInvidious: {' · '.join(copies)}"
    return f"{first}\n{WITHHELD}" if blocked(line) else line


def _recap_lines(rows: list, source: str, sum_up: Callable[[str, list[tuple[str, str]]], Recap] | None) -> list[str]:
    """A `recap:on` feed: its name, then under it the model's items with the links of their posts, then one line
    per post no item covers (all of them without a model). An item the gate would refuse is left out, its posts
    listed."""
    recap = sum_up(source, [(row["title"], _plain_words(row["subtitle"])) for row in rows]) if sum_up else Recap()
    items: list[str] = []
    covered: set[int] = set()
    for item in recap.items:
        links = [md_target(link) for k in item.posts if (link := _link(rows[k]))]
        line = f"  - **{_inline(item.headline, 0)}**" + (f" — {_inline(item.detail, 0)}" if item.detail else "")
        line += "".join(f"{' · ' if n > 1 else ' '}[{n}]({link})" for n, link in enumerate(links, 1))
        if not links or len(links) < len(item.posts) or blocked(line):
            continue
        items.append(line)
        covered.update(item.posts)
    first = f"- **{source}** · {len(rows)} new" + (", summed up" if items else "")
    if recap.error:
        first += " *(not all summed up)*" if items else " *(no summary: the model gave none)*"
    rest = [f"  - {_head(row, RECAP_TITLE)}" for k, row in enumerate(rows) if k not in covered]
    return [first, *items, *(f"  - {WITHHELD}" if blocked(line) else line for line in rest)]


def _plain_words(subtitle: str) -> str:
    return "" if not subtitle or boilerplate(subtitle) else subtitle


# --- a channel's day of videos: an album, or a few with their picture and the rest as links ---------------------

_ART_TRACK = "provided to youtube by"  # how YouTube's own art-track videos describe themselves
_ART_END = re.compile(r"℗|©|\bReleased on:|\bAuto-generated by YouTube", re.I)
_MUSIC = re.compile(r"official\s+(?:audio|visuali[sz]er|lyric)|\((?:audio|lyrics?|visuali[sz]er)\)|\blyric video\b"
                    r"|\bfull album\b|\btrack\s*\d|\bvisuali[sz]er\b", re.I)
_MUSIC_CHANNEL = re.compile(r"\s-\sTopic$|VEVO$", re.I)
_SEPARATORS = (" - ", " – ", " — ", " | ", ": ")


def _day(row) -> str:
    return (row["published"] or row["first_seen"] or "")[:10]


def _art_album(subtitle: str, channel: str) -> str:
    """The album an art track belongs to, from its description ("Provided to YouTube by Label · Song · Artist
    Album ℗ 2026 …", read as one line), "" if it is none: the words after the last "·" up to "℗", the channel's
    artist name taken off the front."""
    if not subtitle.lower().startswith(_ART_TRACK) or "·" not in subtitle:
        return ""
    rest = _ART_END.split(subtitle.rsplit("·", 1)[1])[0].strip(" …")
    artist = _MUSIC_CHANNEL.sub("", channel).strip()
    if artist and rest.lower().startswith(artist.lower() + " "):
        rest = rest[len(artist):].strip()
    return rest


def _shared_name(titles: list[str]) -> tuple[str, list[str]]:
    """(the words every title starts or ends with, up to a separator such as " - ", the titles without them), or
    ("", titles) when they share none."""
    def cut(texts: list[str]) -> str:
        common = texts[0]
        for text in texts[1:]:
            while not text.startswith(common):
                common = common[:-1]
        ends = [common.rfind(sep) + len(sep) for sep in _SEPARATORS if sep in common]
        return common[:max(ends)] if ends else ""
    prefix = cut(titles)
    if len(prefix.strip(" -–—|:")) >= 3:
        return prefix.strip(" -–—|:"), [t[len(prefix):].strip() or t for t in titles]
    suffix = cut([t[::-1] for t in titles])[::-1]
    if len(suffix.strip(" -–—|:")) >= 3:
        return suffix.strip(" -–—|:"), [t[:-len(suffix)].strip() or t for t in titles]
    return "", titles


def _album(rows: list, channel: str) -> tuple[str, list, list[str]]:
    """(album name, its rows, their track titles) for the tracks of one album among a channel's day of videos, or
    ("", [], []). Art tracks are told by their description; other videos only when all of the day's share the
    album's name in their title and are music (a music word in most titles, or a "- Topic"/VEVO channel)."""
    if len(rows) < ALBUM_TRACKS:
        return "", [], []
    by_album: dict[str, list] = {}
    for row in rows:
        if name := _art_album(row["subtitle"], channel):
            by_album.setdefault(name.lower(), []).append((name, row))
    if by_album:
        best = max(by_album.values(), key=len)
        if len(best) >= ALBUM_TRACKS:
            return best[0][0], [r for _, r in best], [r["title"] for _, r in best]
    titles = [row["title"] for row in rows]
    name, tracks = _shared_name(titles)
    musical = _MUSIC_CHANNEL.search(channel) or sum(bool(_MUSIC.search(t)) for t in titles) * 2 > len(titles)
    return (name, rows, tracks) if name and musical else ("", [], [])


def _video(row, source: str) -> str:
    """One video: a paragraph, its thumbnail first, its text under it, then its Invidious link."""
    link = _link(row)
    subtitle = _subtitle(row["subtitle"])
    text = f"{_head(row)} — {source}" + (f" · {subtitle}" if subtitle else "")
    if copy := _invidious(row):
        text += f"\n[Invidious]({copy})"
    if blocked(text):  # a last look, in case escaping ever produced a pattern
        return f"{WITHHELD} — {source}"
    picture = _thumbnail(link) if link else ""
    return f"{picture}\n{text}" if picture else text


def _channel_items(rows: list, source: str, channel: str) -> list[str]:
    """A channel's videos as paragraphs, a day at a time: an album as one, then THUMBNAILS_A_DAY videos with their
    picture, then the rest of that day as links in one."""
    days: dict[str, list] = {}
    for row in rows:
        days.setdefault(_day(row), []).append(row)
    items: list[str] = []
    for day_rows in days.values():
        name, album_rows, tracks = _album(day_rows, channel)
        if album_rows:
            title = _title(name, 120)
            first = f"💿 **{title}** — {source} · {len(album_rows)} tracks"
            link = _link(album_rows[0])
            cover = _thumbnail(link) if link else ""
            heads = [_head(row, 120, track) for row, track in zip(album_rows, tracks)]
            item = _links_item(first, heads, album_rows)
            items.append(f"{cover}\n{item}" if cover and WITHHELD not in item else item)
        rest = [row for row in day_rows if row not in album_rows]
        items += [_video(row, source) for row in rest[:THUMBNAILS_A_DAY]]
        if more := rest[THUMBNAILS_A_DAY:]:
            items.append(_links_item(f"**{source}** · {len(more)} more that day", [_head(row, 120) for row in more],
                                     more))
    return items


def _single_blanks(lines: list[str]) -> list[str]:
    """`lines` without blank ones at either end or two in a row."""
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    return kept[:-1] if kept and not kept[-1] else kept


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


def prepare(pending: list, feeds: list[Feed], feed_rows: dict, heading: str = HEADING,
            sum_up: Callable[[str, list[tuple[str, str]]], Recap] | None = None) -> Announcement:
    """The block (under `heading`) for the posts in `pending` (FeedStore.pending()) of `feeds`; `sum_up` writes the
    summary of a `recap:on` feed (recap.Summarizer), without it their posts are listed.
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
    shorts: list[str] = []  # every group's, for the end
    shorts_shown = 0
    waiting: set[int] = set()  # past IN_BLOCK: left to the next brief
    for group in groups:
        in_group = [f for f in feeds if f.group == group and f.url in picked]
        in_group.sort(key=lambda f: (not f.priority, order[f.url]))
        group_lines: list[str] = []
        for feed in in_group:
            room = max(0, IN_BLOCK - out.shown)
            rows = picked[feed.url][:room]
            waiting.update(row["id"] for row in picked[feed.url][room:])
            if not rows:
                continue
            source = _source(feed, rows[0]["feed_title"], feed.url)
            box = "[ ] " if feed.readlater else ""
            if feed.recap:
                group_lines += _recap_lines(rows, source, sum_up)
            elif (feed.platform or platform_of(feed.url)) == "youtube":
                channel = feed.name or rows[0]["feed_title"] or _handle(feed)
                short = [row for row in rows if _SHORT.match(row["url"] or "")]
                for item in _channel_items([row for row in rows if row not in short], source, channel):
                    group_lines += ["", item, ""]
                for item in _channel_items(short, source, channel):
                    shorts += [item, ""]
                shorts_shown += len(short)
            else:
                for row in rows:  # one item: one post
                    subtitle = _subtitle(row["subtitle"])
                    line = f"- {box}{_head(row)} — {source}" + (f" · {subtitle}" if subtitle else "")
                    group_lines.append(f"- {box}{WITHHELD} — {source}" if blocked(line) else line)
            out.shown += len(rows)
            out.sources += 1
        if group_lines:
            if group:
                lines.append(f"**{_inline(group, 80)}**")
            lines += group_lines
    if shorts:
        lines += ["", f"{SHORTS} — {shorts_shown}", "", *shorts]
    if waiting:
        lines.append(f"- … and {len(waiting)} more, in the next brief")
        out.announced = [i for i in out.announced if i not in waiting]
    lines = _single_blanks(lines)
    problems = _problems(feeds, feed_rows)
    if out.shown or problems:
        out.block = [f"{heading} — {out.shown}" if out.shown else f"{heading} — nothing new", ""] + lines
        if problems:
            out.block += ([""] if lines else []) + problems
    return out
