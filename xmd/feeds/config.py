"""sources/rss.md: the feeds you follow (Substack, blogs, any RSS or Atom feed, YouTube channels).

The same grammar as sources/x.md (xmd/core/config.py), with a feed's address where a handle would be:

    // a comment
    substack:example                         // https://example.substack.com/feed
    https://blog.example.org/feed | name:Example Blog
    https://news.example.org/rss | recap:on  // its new posts summed up in a few items

    ## economics | readlater:off
    https://example.com/rss.xml | priority:high
    youtube:UCxxxxxxxxxxxxxxxxxxxxxx | only:interview
    https://site.example/ | page:/Post/      // no feed: the page's links under /Post/ are its posts (page.py)

One difference: a URL holds `//` and may hold `#`, so here a comment starts only at the beginning of a line or after a
space (`https://a.example/feed // mine` is a feed and a comment; `https://a.example/#x` is a link).

sources/yt.md: the YouTube channels you follow, in the same grammar, one channel per line:

    @channel_name                            // https://www.youtube.com/@channel_name
    https://www.youtube.com/@channel_name
    youtube:UCxxxxxxxxxxxxxxxxxxxxxx          // by the channel's id

A channel's `@` page is no feed: its feed (videos.xml?channel_id=UC...) is looked up at the first fetch (run.py,
discover.py) and kept in feeds.db. Both lists make one: a feed listed in both is read once, as rss.md lists it.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..core.config import (_QUOTES, HIDE, NAME, ONLY, PAGE, PRIORITY, READLATER, RECAP, _read_fields, _split,
                           read_digest_dir, read_sources_dir, read_storage)
from ..core.urls import web_link

log = logging.getLogger("xmd")

LIST_NAME = "rss.md"
LABEL = "sources/rss.md"
YT_LIST_NAME = "yt.md"
YT_LABEL = "sources/yt.md"
DB_NAME = "feeds.db"
_FEED_VARIABLES = (NAME, PRIORITY, READLATER, RECAP, ONLY, HIDE, PAGE)
_GROUP_VARIABLES = (READLATER, ONLY, HIDE)
_YT_VARIABLES = (NAME, PRIORITY, READLATER, ONLY, HIDE)  # no `page:`: a channel always has its feed
_SUBSTACK = re.compile(r"substack:\s*([a-z0-9][a-z0-9-]{0,62})", re.I)
_YOUTUBE = re.compile(r"youtube:\s*(UC[A-Za-z0-9_-]{22})")
YT_HANDLE = re.compile(r"[\w.-]{3,30}")  # a channel's @handle: letters of any script (@Вася too), digits, _ . -
_YT_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com")
_YT_CHANNEL = re.compile(r"/channel/(UC[A-Za-z0-9_-]{22})/?")
_COMMENT_MARKS = ("//", "#")


@dataclass(frozen=True)
class Feed:
    url: str  # the feed's address, as listed (a shorthand already expanded)
    name: str = ""  # `name:`; "" = the feed's own title, once fetched
    group: str = ""  # from a `## group` header, lowercased; "" = none
    priority: bool = False  # `priority:high`: its new posts are listed first in their group
    readlater: bool = True  # `readlater:off`, its own or its group's: listed in the brief without a box to tick
    recap: bool = False  # `recap:on` (rss.md only): its new posts summed up by the model (recap.py)
    only: tuple[str, ...] = ()  # keep only the posts whose title or subtitle has one of these keywords
    hide: tuple[str, ...] = ()  # drop the posts whose title or subtitle has one of these keywords
    platform: str = ""  # "substack" | "youtube" when the address says so; "" = found out at fetch time
    page: str = ""  # `page:/Post/`: no feed, the address is a web page whose links under this path are its posts


def expand(word: str) -> str | None:
    """A feed's address from what a line starts with: a shorthand (`substack:name`, `youtube:UC...`) or a URL."""
    word = word.strip().strip("<>")
    if m := _SUBSTACK.fullmatch(word):
        return f"https://{m.group(1).lower()}.substack.com/feed"
    if m := _YOUTUBE.fullmatch(word):
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
    return web_link(word)


def expand_channel(word: str) -> str | None:
    """A yt.md line's channel: `@name` or its page (https://www.youtube.com/@name), the page the fetch finds the
    feed behind; `youtube:UC...` or a /channel/UC... address, the channel's feed itself. None for anything else."""
    word = word.strip().strip("<>")
    if word.startswith("@"):
        return f"https://www.youtube.com/@{word[1:]}" if YT_HANDLE.fullmatch(word[1:]) else None
    if m := _YOUTUBE.fullmatch(word):
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
    url = web_link(word if "://" in word else f"https://{word}")
    parts = urlsplit(url or "")
    if not url or (parts.hostname or "").lower() not in _YT_HOSTS:
        return None
    handle = unquote(parts.path)[2:].rstrip("/")  # a copied address may carry @Вася as @%D0%92...
    if parts.path.startswith("/@") and YT_HANDLE.fullmatch(handle):
        return f"https://www.youtube.com/@{handle}"
    if m := _YT_CHANNEL.fullmatch(parts.path):
        return f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}"
    if parts.path == "/feeds/videos.xml" and "channel_id=" in parts.query:
        return url
    return None


def platform_of(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == "substack.com" or host.endswith(".substack.com"):
        return "substack"
    if host in _YT_HOSTS and parts.path.startswith(("/feeds/", "/@", "/channel/")):
        return "youtube"
    return ""


def uncomment(text: str) -> str:
    """`text` up to its comment: a `//` or `#` that opens the line or follows a space, outside double quotes."""
    quoted = False
    for k, char in enumerate(text):
        if char in _QUOTES:
            quoted = not quoted
        elif not quoted and (k == 0 or text[k - 1].isspace()) and text.startswith(_COMMENT_MARKS, k):
            return text[:k]
    return text


def read_feed_list(path: Path, youtube: bool = False) -> list[Feed]:
    """The feeds a sources/rss.md lists (with `youtube`, the channels a sources/yt.md lists), in its order, once
    each (the first listing wins). A missing file is no feeds. A line that is no feed is named in a warning and
    skipped."""
    path = Path(path)
    label = YT_LABEL if youtube else LABEL
    if not path.exists():
        return []
    feeds: list[Feed] = []
    seen: set[str] = set()
    group, of_group = "", {}
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), start=1):
        stripped = line.strip()
        if stripped.startswith("##"):
            name, _, options = uncomment(stripped.lstrip("#")).partition("|")
            group = name.strip().lower()
            of_group = _read_fields(_split(options, "|"), _GROUP_VARIABLES, f"group {group!r}", label)
            continue
        line = uncomment(line).strip()
        if not line:
            continue
        parts = _split(line, "|")
        url = expand_channel(parts[0]) if youtube else expand(parts[0])
        if url is None:
            what = ("a YouTube channel (@name, https://www.youtube.com/@name or youtube:UC...)" if youtube
                    else "a feed address (https://..., substack:name or youtube:UC...)")
            log.warning("%s line %d: %r is not %s: skipped", label, number, parts[0].strip()[:80], what)
            continue
        if url in seen:
            log.warning("%s line %d: %s is listed twice: the first listing is used", label, number, url)
            continue
        seen.add(url)
        said = _read_fields(parts[1:], _YT_VARIABLES if youtube else _FEED_VARIABLES, f"line {number}", label,
                            legacy_name=False)
        feeds.append(Feed(
            url=url, name=said.get(NAME, ""), group=group, priority=said.get(PRIORITY, False),
            readlater=said.get(READLATER, of_group.get(READLATER, True)),
            recap=said.get(RECAP, False),
            only=of_group.get(ONLY, ()) + said.get(ONLY, ()), hide=of_group.get(HIDE, ()) + said.get(HIDE, ()),
            platform=platform_of(url), page=said.get(PAGE, ""),
        ))
    return feeds


def read_feeds(paths: "FeedPaths") -> list[Feed]:
    """rss.md's feeds, then yt.md's channels: one list, each feed once (rss.md's listing wins)."""
    feeds = read_feed_list(paths.feed_list)
    seen = {f.url for f in feeds}
    for feed in read_feed_list(paths.yt_list, youtube=True):
        if feed.url in seen:
            log.warning("%s: %s is in %s too: that listing is used", YT_LABEL, feed.url, LABEL)
            continue
        seen.add(feed.url)
        feeds.append(feed)
    return feeds


@dataclass(frozen=True)
class FeedPaths:
    """Where the feeds' lists and their database are, from a sources.yaml: rss.md and yt.md next to x.md, feeds.db
    next to xmd.db. None needs the X key, so the feeds work with or without X."""

    feed_list: Path
    db: Path
    digests: Path
    yt_list: Path


def feed_paths(config_path: str | Path = "sources.yaml") -> FeedPaths:
    sources = read_sources_dir(config_path)
    return FeedPaths(feed_list=sources / LIST_NAME, db=read_storage(config_path).with_name(DB_NAME),
                     digests=read_digest_dir(config_path), yt_list=sources / YT_LIST_NAME)
