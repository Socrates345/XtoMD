"""A web page watched as if it were a feed, for a site that has none (`https://site.example/ | page:/Post/` in
sources/rss.md).

Each fetch reads the page's links, keeps those on the same site whose path starts with the prefix the line gives
(`/Post/`), and makes each one a post: its link text is the title. There is no date and no summary, so a post is new
when the page shows a link it never showed before; on the first fetch, every link is taken as already there
(store.py: a post without a date seen on a feed's first fetch is never announced).

The page goes through the same fetch as a feed (fetch.py: the address guard, the size cap, conditional GET). Only its
links are read, with Python's own HTML parser; no script runs.
"""

from __future__ import annotations

import re
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..core.urls import canonical, web_link
from .parse import MAX_ENTRIES, MAX_TITLE, Entry, NotAFeed, Parsed

MAX_PAGE_CHARS = 2_000_000  # of decoded text read: a page past this is not a blog's index
PREFIX = re.compile(r"/[^\s?#\"'<>|]{0,199}")
MIN_SUGGESTED = 3  # links a path needs on a page to be suggested as its posts' prefix


class _Links(HTMLParser):
    """Every <a href> of a page with the words inside it, and the page's <title>."""

    _SKIP = {"script", "style", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.title = ""
        self._href: str | None = None
        self._words: list[str] = []
        self._in_title = False
        self._skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skipping += 1
        elif tag == "a":
            self._close()
            self._href = dict(attrs).get("href") or ""
            self._words = []
        elif tag == "title" and not self.title:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skipping:
            self._skipping -= 1
        elif tag == "a":
            self._close()
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skipping:
            return
        if self._in_title:
            self.title += data
        if self._href is not None:
            self._words.append(data)

    def _close(self):
        if self._href is not None:
            self.links.append((self._href, " ".join("".join(self._words).split())))
        self._href = None


def _read(body: bytes, content_type: str) -> _Links:
    charset = re.search(r"charset=([\w-]+)", content_type or "", re.I)
    try:
        text = body.decode(charset.group(1) if charset else "utf-8", "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    page = _Links()
    try:
        page.feed(text[:MAX_PAGE_CHARS])
        page.close()
    except (AssertionError, ValueError):  # a malformed declaration: what was read so far is what there is
        pass
    return page


def _same_site(a: str, b: str) -> bool:
    def host(url: str) -> str:
        return (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return host(a) == host(b)


def check_prefix(prefix: str) -> str:
    """`prefix` as a page line takes it (`/Post/`), or ValueError."""
    prefix = prefix.strip()
    if not PREFIX.fullmatch(prefix):
        raise ValueError("a page's prefix is the path its posts' links start with, such as /Post/ or /blog/")
    return prefix


def parse_page(body: bytes, base_url: str, prefix: str, content_type: str = "") -> Parsed:
    """The posts a page links to under `prefix`, in the page's order. NotAFeed when it links to none."""
    page = _read(body, content_type)
    entries: dict[str, Entry] = {}
    for href, words in page.links:
        url = web_link(urljoin(base_url, href.strip()).split("#", 1)[0])
        if not url or not _same_site(url, base_url):
            continue
        path = urlsplit(url).path
        if not path.startswith(prefix) or path.rstrip("/") == prefix.rstrip("/"):
            continue
        key = canonical(url)
        title = words[:MAX_TITLE]
        if key in entries:
            if not entries[key].title and title:  # a picture's link first, its headline's after
                entries[key].title = title
            continue
        if len(entries) < MAX_ENTRIES:
            entries[key] = Entry(key=f"url:{key}", url=url, title=title)
    found = [e for e in entries.values() if e.title]
    if not found:
        raise NotAFeed(f"no link under {prefix} on the page")
    return Parsed(title=" ".join(page.title.split())[:MAX_TITLE], site_url=base_url, entries=found)


def suggest_prefixes(body: bytes, base_url: str, content_type: str = "") -> list[tuple[str, int]]:
    """The paths most of a page's links to its own site start with (`[("/Post/", 60)]`): where its posts likely
    are, for a site with no feed."""
    counts: Counter = Counter()
    for href, words in _read(body, content_type).links:
        url = web_link(urljoin(base_url, href.strip()))
        if not url or not words or not _same_site(url, base_url):
            continue
        parts = urlsplit(url).path.split("/")
        if len(parts) >= 3 and parts[1] and parts[2]:  # /Post/slug: a folder with something in it
            counts[f"/{parts[1]}/"] += 1
    return [(prefix, n) for prefix, n in counts.most_common(3) if n >= MIN_SUGGESTED]
