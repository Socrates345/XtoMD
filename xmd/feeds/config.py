"""sources/rss.md: the feeds you follow (Substack, blogs, any RSS or Atom feed, YouTube channels).

The same grammar as sources/x.md (xmd/core/config.py), with a feed's address where a handle would be:

    // a comment
    substack:example                         // https://example.substack.com/feed
    https://blog.example.org/feed | name:Example Blog

    ## economics | readlater:off
    https://example.com/rss.xml | priority:high
    youtube:UCxxxxxxxxxxxxxxxxxxxxxx | only:interview
    https://site.example/ | page:/Post/      // no feed: the page's links under /Post/ are its posts (page.py)

One difference: a URL holds `//` and may hold `#`, so here a comment starts only at the beginning of a line or after a
space (`https://a.example/feed // mine` is a feed and a comment; `https://a.example/#x` is a link).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from ..core.config import (_QUOTES, HIDE, NAME, ONLY, PAGE, PRIORITY, READLATER, _read_fields, _split,
                           read_digest_dir, read_sources_dir, read_storage)
from ..core.urls import web_link

log = logging.getLogger("xmd")

LIST_NAME = "rss.md"
LABEL = "sources/rss.md"
DB_NAME = "feeds.db"
_FEED_VARIABLES = (NAME, PRIORITY, READLATER, ONLY, HIDE, PAGE)
_GROUP_VARIABLES = (READLATER, ONLY, HIDE)
_SUBSTACK = re.compile(r"substack:\s*([a-z0-9][a-z0-9-]{0,62})", re.I)
_YOUTUBE = re.compile(r"youtube:\s*(UC[A-Za-z0-9_-]{22})")
_COMMENT_MARKS = ("//", "#")


@dataclass(frozen=True)
class Feed:
    url: str  # the feed's address, as listed (a shorthand already expanded)
    name: str = ""  # `name:`; "" = the feed's own title, once fetched
    group: str = ""  # from a `## group` header, lowercased; "" = none
    priority: bool = False  # `priority:high`: its new posts are listed first in their group
    readlater: bool = True  # `readlater:off`, its own or its group's: announced in the brief, not added to Read later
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


def platform_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    if host == "substack.com" or host.endswith(".substack.com"):
        return "substack"
    if host in ("youtube.com", "www.youtube.com") and urlsplit(url).path.startswith("/feeds/"):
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


def read_feed_list(path: Path) -> list[Feed]:
    """The feeds a sources/rss.md lists, in its order, once each (the first listing wins). A missing file is no
    feeds. A line that is no feed is named in a warning and skipped."""
    path = Path(path)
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
            of_group = _read_fields(_split(options, "|"), _GROUP_VARIABLES, f"group {group!r}", LABEL)
            continue
        line = uncomment(line).strip()
        if not line:
            continue
        parts = _split(line, "|")
        url = expand(parts[0])
        if url is None:
            log.warning("%s line %d: %r is not a feed address (https://..., substack:name or youtube:UC...): skipped",
                        LABEL, number, parts[0].strip()[:80])
            continue
        if url in seen:
            log.warning("%s line %d: %s is listed twice: the first listing is used", LABEL, number, url)
            continue
        seen.add(url)
        said = _read_fields(parts[1:], _FEED_VARIABLES, f"line {number}", LABEL, legacy_name=False)
        feeds.append(Feed(
            url=url, name=said.get(NAME, ""), group=group, priority=said.get(PRIORITY, False),
            readlater=said.get(READLATER, of_group.get(READLATER, True)),
            only=of_group.get(ONLY, ()) + said.get(ONLY, ()), hide=of_group.get(HIDE, ()) + said.get(HIDE, ()),
            platform=platform_of(url), page=said.get(PAGE, ""),
        ))
    return feeds


@dataclass(frozen=True)
class FeedPaths:
    """Where the feeds' list and their database are, from a sources.yaml: rss.md next to x.md, feeds.db next to
    xmd.db. Neither needs the X key, so the feeds work with or without X."""

    feed_list: Path
    db: Path
    digests: Path


def feed_paths(config_path: str | Path = "sources.yaml") -> FeedPaths:
    return FeedPaths(feed_list=read_sources_dir(config_path) / LIST_NAME,
                     db=read_storage(config_path).with_name(DB_NAME),
                     digests=read_digest_dir(config_path))
