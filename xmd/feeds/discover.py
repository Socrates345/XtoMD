"""From an address you paste to the feed behind it: when a feed is added, and at fetch time for a page rss.md lists
as if it were a feed (run.py; once, then the feed found is asked instead).

Tried in order: the address itself (it may already be a feed, or a shorthand); the feeds a page announces in its
`<link rel="alternate">` tags; then the usual places (/feed, /rss, ...) at the root of its site. Every request goes
through the same guarded fetch as the brief's (fetch.py, net.py). The answer comes with the feed's three latest
titles, so you can see it's the right one before it is written to rss.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

from ..core.urls import web_link
from .config import expand
from .fetch import Fetched, fetch_one
from .net import Resolver, resolve
from .page import parse_page, suggest_prefixes
from .parse import NotAFeed, Parsed, parse_feed

_YT_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com")
# a channel's page names its own id here (the feed it announces, when it does, is tried first)
_YT_OWN_ID = re.compile(r'<link\s+rel="canonical"\s+href="https://www\.youtube\.com/channel/(UC[A-Za-z0-9_-]{22})"'
                        r'|<meta\s+itemprop="(?:identifier|channelId)"\s+content="(UC[A-Za-z0-9_-]{22})"')
COMMON_PATHS = ("/feed", "/rss", "/feed.xml", "/atom.xml", "/index.xml", "/rss.xml")
FEED_TYPES = ("application/rss+xml", "application/atom+xml", "application/feed+xml", "application/xml", "text/xml")
MAX_CANDIDATES = 4


class NoFeed(LookupError):
    """No feed found from that address. `prefixes`: where the page's posts likely are, to watch it as a page
    (page.py), most links first."""

    def __init__(self, message: str, prefixes: list[tuple[str, int]] | None = None):
        super().__init__(message)
        self.prefixes = prefixes or []


@dataclass
class Discovered:
    url: str
    title: str
    latest: list[str] = field(default_factory=list)
    page: str = ""  # watched as a page, its posts under this path (watch_page)
    parsed: Parsed | None = field(default=None, repr=False)  # the feed as fetched, so a fetch run need not ask again


class _Alternates(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        found = {k.lower(): (v or "") for k, v in attrs}
        if "alternate" in found.get("rel", "").lower().split() and found.get("type", "").lower() in FEED_TYPES:
            self.links.append(found.get("href", ""))


def _try(client: httpx.Client, url: str, resolver: Resolver) -> tuple[Parsed | None, bytes, str]:
    """(the parsed feed or None, the body, where it came from)."""
    got = fetch_one(client, url, resolver=resolver)
    if got.status != "ok":
        return None, b"", url
    where = got.final_url or url
    try:
        return parse_feed(got.body, where, got.content_type), got.body, where
    except NotAFeed:
        return None, got.body, where


def discover(address: str, client: httpx.Client, resolver: Resolver = resolve,
             fetched: Fetched | None = None) -> Discovered:
    """`fetched`: the address's answer when the caller already has it (run.py), so the page is not asked twice."""
    url = expand(address) or web_link(f"https://{address.strip()}")
    if url is None:
        raise NoFeed("not a web address")
    if fetched is not None and fetched.status == "ok":
        body, where = fetched.body, fetched.final_url or url
        try:
            parsed = parse_feed(body, where, fetched.content_type)
        except NotAFeed:
            parsed = None
    else:
        parsed, body, where = _try(client, url, resolver)
    found = url
    first_body = (body, where) if parsed is None else None  # the page itself: where its posts are, if no feed
    if parsed is None:
        page = _Alternates()
        try:
            page.feed(body.decode("utf-8", "replace")[:500_000])
        except (AssertionError, ValueError):
            pass
        root = f"{urlsplit(where).scheme}://{urlsplit(where).netloc}"
        candidates = [link for href in page.links if (link := web_link(urljoin(where, href)))][:MAX_CANDIDATES]
        if (urlsplit(where).hostname or "").lower() in _YT_HOSTS:  # /feed, /rss... mean nothing there
            candidates += [f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1) or m.group(2)}"
                           for m in _YT_OWN_ID.finditer(body.decode("utf-8", "replace")[:2_000_000])][:1]
        else:
            candidates += [root + path for path in COMMON_PATHS]
        for candidate in list(dict.fromkeys(candidates))[:MAX_CANDIDATES + len(COMMON_PATHS)]:
            parsed, _, _ = _try(client, candidate, resolver)
            if parsed is not None:
                found = candidate
                break
    if parsed is None or not parsed.entries and not parsed.title:
        raise NoFeed("no feed found there", suggest_prefixes(*(first_body or (body, where))))
    return Discovered(url=found, title=parsed.title, latest=[e.title for e in parsed.entries[:3]], parsed=parsed)


def watch_page(address: str, prefix: str, client: httpx.Client, resolver: Resolver = resolve) -> Discovered:
    """A page with no feed, read as one: its links under `prefix` (page.py). NoFeed if it has none."""
    url = web_link(address.strip()) or web_link(f"https://{address.strip()}")
    if url is None:
        raise NoFeed("not a web address")
    got = fetch_one(client, url, resolver=resolver)
    if got.status != "ok":
        raise NoFeed(got.error or "the page did not answer")
    try:
        parsed = parse_page(got.body, got.final_url or url, prefix, got.content_type)
    except NotAFeed as exc:
        raise NoFeed(str(exc), suggest_prefixes(got.body, got.final_url or url, got.content_type)) from None
    return Discovered(url=url, title=parsed.title, latest=[e.title for e in parsed.entries[:3]], page=prefix)
