"""A feed's bytes into entries: what each post is called, where it is, a few words about it, when it was published.

feedparser reads RSS 0.9x/1.0/2.0 and Atom, broken ones included. It is only ever given the bytes (given a string
that looks like a URL or a path it would fetch or open it), and it refuses external entities itself; a body that
declares entities of its own (`<!ENTITY`, the "billion laughs" bomb) is refused before it gets that far, since no
real feed needs one. Titles and subtitles are reduced to plain words here (HTML dropped by the standard library's
parser, never by a regular expression); escaping them for markdown is the writer's job (announce.py).
"""

from __future__ import annotations

import calendar
import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser

import feedparser

from ..core.urls import canonical, web_link

ENTITY_SCAN = 64 * 1024  # where an entity declaration would be: in the prolog, before the first element
SUBTITLE_WORDS = 20
MAX_TITLE = 300  # characters: past this it is not a title
MAX_ENTRIES = 200  # per fetch: a feed carries its latest few dozen; more is a dump, not a feed


class NotAFeed(ValueError):
    """The body is not a feed (an HTML page, an error page, something refused)."""


class _Text(HTMLParser):
    """The words of an HTML fragment: tags dropped, entities decoded, script and style skipped."""

    _SKIP = {"script", "style", "noscript", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.words: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skipping += 1
        else:
            self.words.append(" ")  # <p>, <br>: a word boundary

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skipping:
            self._skipping -= 1
        else:
            self.words.append(" ")

    def handle_data(self, data):
        if not self._skipping:
            self.words.append(data)


def plain_text(fragment: str) -> str:
    """`fragment` (HTML or plain text) as one line of words."""
    parser = _Text()
    try:
        parser.feed(fragment or "")
        parser.close()
    except (AssertionError, ValueError):  # a malformed declaration: what was read so far is what there is
        pass
    return " ".join("".join(parser.words).split())


# A feed's "summary" that says nothing about the post: an aggregator's link to its thread ("Comments", Hacker News's
# own feed), or hnrss.org's "Article URL: … Comments URL: … Points: … # Comments: …" stub.
_BOILERPLATE = re.compile(r"(?:\d+\s+)?(?:comments?|discuss(?:ion)?)(?:\s*\(\d+\))?|article url:.*comments url:.*", re.I)


def boilerplate(text: str) -> bool:
    """Whether a subtitle is only a link's label ("Comments", "Discuss") or an aggregator's stub, no words of its own."""
    return bool(_BOILERPLATE.fullmatch(text.strip().rstrip("…").strip()))


def first_words(text: str, count: int = SUBTITLE_WORDS) -> str:
    words = text.split()
    return " ".join(words[:count]) + ("…" if len(words) > count else "")


@dataclass
class Entry:
    key: str  # what tells this post from the feed's others, for good: its guid, else its link, else a hash
    url: str  # http(s) only; "" if the feed gave none worth keeping
    title: str
    subtitle: str = ""  # the feed's own few words about the post (SUBTITLE_WORDS at most)
    author: str = ""
    published: datetime | None = None  # UTC

    @property
    def canonical_url(self) -> str:
        return canonical(self.url) if self.url else ""


@dataclass
class Parsed:
    title: str = ""
    site_url: str = ""
    generator: str = ""
    entries: list[Entry] = field(default_factory=list)


def _when(entry) -> datetime | None:
    for name in ("published_parsed", "updated_parsed"):
        value = entry.get(name)
        if value:
            try:
                return datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc)
            except (OverflowError, ValueError, TypeError):
                continue
    return None


def _link(entry) -> str:
    link = web_link(entry.get("link", ""))
    if link:
        return link
    for candidate in entry.get("links", []) or []:
        if candidate.get("rel", "alternate") == "alternate" and (link := web_link(candidate.get("href", ""))):
            return link
    return ""


def _subtitle(entry, title: str) -> str:
    for source in (entry.get("summary", ""), *(c.get("value", "") for c in entry.get("content", []) or [])):
        text = plain_text(source)
        if text and text != title and not boilerplate(text):
            return first_words(text)
    return ""


def parse_feed(body: bytes, base_url: str, content_type: str = "") -> Parsed:
    """The entries of a feed body, newest first as the feed lists them. NotAFeed if it is none."""
    if b"\x00" in body[:1024]:  # UTF-16 or 32: no feed in use needs it, and it would hide a declaration from the scan
        raise NotAFeed("unsupported encoding")
    if b"<!ENTITY" in body[:ENTITY_SCAN].upper():
        raise NotAFeed("declares entities")
    data = feedparser.parse(io.BytesIO(body), response_headers={
        "content-location": base_url, "content-type": content_type or "application/xml"})
    if not data.get("version") and not data.entries:
        raise NotAFeed("not a feed")
    feed = data.get("feed", {})
    parsed = Parsed(title=plain_text(feed.get("title", ""))[:MAX_TITLE], site_url=web_link(feed.get("link", "")) or "",
                    generator=plain_text(str(feed.get("generator", ""))))
    seen: set[str] = set()
    for entry in data.entries[:MAX_ENTRIES]:
        title = plain_text(entry.get("title", ""))[:MAX_TITLE]
        url = _link(entry)
        published = _when(entry)
        guid = str(entry.get("id", "") or "").strip()
        if guid:
            key = "id:" + guid[:500]
        elif url:
            key = "url:" + canonical(url)
        else:
            key = "hash:" + hashlib.sha256(f"{title}\0{published}".encode()).hexdigest()[:32]
        if key in seen or not (title or url):
            continue
        seen.add(key)
        parsed.entries.append(Entry(key=key, url=url, title=title or url, subtitle=_subtitle(entry, title),
                                    author=plain_text(entry.get("author", ""))[:120], published=published))
    return parsed
