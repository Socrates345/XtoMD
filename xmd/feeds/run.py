"""The feeds' two moments in a brief's life: fetch (make_brief.py, or `xmd feeds fetch`), then announce and mark
(assemble_brief.py, once the brief file exists: what a brief failed to write is shown again next time).

Nothing here needs the X key, and nothing here may stop a brief: a feed that fails is reported, and the X part goes
on.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .announce import Announcement, prepare
from .config import feed_paths, read_feeds
from .discover import NoFeed, discover
from .fetch import RUN_SECONDS, Fetched, fetch_many, fetch_one, new_client
from .net import Resolver, resolve
from .page import check_prefix, parse_page
from .parse import NotAFeed, Parsed, parse_feed
from .store import FeedStore

log = logging.getLogger("xmd")


@dataclass
class UpdateReport:
    listed: int = 0
    asked: int = 0
    unchanged: int = 0
    new: int = 0
    failed: list[str] = field(default_factory=list)  # "url: our words"

    def line(self) -> str:
        if not self.listed:
            return "feeds: none listed (sources/rss.md)"
        said = f"feeds: {self.listed} listed, {self.asked} asked ({self.unchanged} unchanged), {self.new} new post(s)"
        return said + (f", {len(self.failed)} failed" if self.failed else "")


def update(config_path: str | Path = "sources.yaml", now: datetime | None = None,
           client: httpx.Client | None = None, resolver: Resolver = resolve,
           run_seconds: float = RUN_SECONDS) -> UpdateReport:
    """Fetch the feeds rss.md and yt.md list that are due, and store what they hold. Neither list: nothing at all
    happens (no feeds.db is made).

    A listed address that answers with a web page, not a feed, gets its feed looked up (discover.py), as `xmd feeds
    add` would: the feed found is read now and asked instead from then on (feeds.db, never rss.md)."""
    now = now or datetime.now(timezone.utc)
    deadline = time.monotonic() + run_seconds
    paths = feed_paths(config_path)
    feeds = read_feeds(paths)
    report = UpdateReport(listed=len(feeds))
    if not feeds:
        return report
    store = FeedStore(paths.db)
    store.sync(feeds, now)
    due = store.due(feeds, now)
    report.asked = len(due)
    listed_pages = {f.url: f.page for f in feeds if f.page}  # watched web pages: their links are the posts
    pages = {**{r["url"]: r["found_page"] for r in due if r["found_page"]}, **listed_pages}  # + those with no feed
    asked = {r["url"]: r["found_url"] or r["url"] for r in due}  # what is fetched for each listed address
    wanted = dict.fromkeys((asked[r["url"]], r["etag"], r["last_modified"]) for r in due)  # each address once
    listed_as: dict[str, str] = {}  # what is fetched -> the listed address it stands for (the first, if several)
    for row in due:
        listed_as.setdefault(asked[row["url"]], row["url"])
    own = client is None
    client = client or new_client()

    def read(fetched: Fetched) -> _Read:
        """In the thread that fetched it: the body read, its feed looked up if it is a page, then let go."""
        url = listed_as[fetched.url]
        try:
            return _read(replace(fetched, url=url), fetched.url, pages.get(url), url in listed_pages, deadline,
                         client, resolver)
        except Exception as exc:  # noqa: BLE001  (one odd feed must not cost its site's others, nor the brief)
            return _Read(replace(fetched, url=url, status="error", body=b"", error=type(exc).__name__))

    try:
        results = fetch_many(list(wanted), client, resolver, run_seconds, then=read)
    finally:
        if own:
            client.close()
    for row in due:
        got = results[asked[row["url"]]]
        fetched = replace(got.fetched, url=row["url"])
        if got.found is not None and got.fetched.url == row["url"]:
            store.found_feed(row["url"], *got.found)
        if fetched.status == "not-modified":
            report.unchanged += 1
        report.new += store.record(fetched, got.parsed, now)
        if fetched.status == "error" or (fetched.status == "ok" and got.parsed is None):
            report.failed.append(f"{fetched.url}: {fetched.error or 'not a feed'}")
    store.forget(now)
    return report


@dataclass
class _Read:
    """One fetched address, read: its body is gone, what it held is in `parsed`."""
    fetched: Fetched
    parsed: Parsed | None = None
    found: tuple[str, str] | None = None  # (found_url, found_page) to remember for it (store.found_feed)


def _read(fetched: Fetched, asked: str, page: str | None, listed_page: bool, deadline: float,
          client: httpx.Client, resolver: Resolver) -> _Read:
    """`fetched` (under its listed address; `asked`: what was fetched for it) parsed as a feed, or as a page under
    `page`. A page where a feed was expected gets its feed looked up, while the run has time for it."""
    if fetched.status != "ok":
        return _Read(replace(fetched, body=b""))
    where = fetched.final_url or fetched.url
    try:
        parsed = (parse_page(fetched.body, where, page, fetched.content_type) if page is not None
                  else parse_feed(fetched.body, where, fetched.content_type))
        return _Read(replace(fetched, body=b""), parsed)
    except NotAFeed as exc:
        fetched.error = str(exc)
    if listed_page or time.monotonic() >= deadline:
        return _Read(replace(fetched, body=b""))
    got, parsed, found = _look_up(fetched, asked, client, resolver)
    return _Read(replace(got, body=b""), parsed, found)


def _look_up(fetched: Fetched, asked: str, client: httpx.Client, resolver: Resolver):
    """(what to record, what to read or None, what to remember) for a listed address that gave no feed (`asked`:
    what was fetched for it). Its feed, looked up; with none, its page, watched under the path most of its links
    start with (page.py); else why not: the parser's reason and where the answer came from."""
    reason = f"{fetched.error or 'not a feed'} ({fetched.content_type.split(';')[0] or 'no type'} from " \
             f"{fetched.final_url or asked})"
    own_page = asked == fetched.url  # what was fetched is the listed page itself: no need to ask for it again
    try:
        found = discover(fetched.url, client, resolver, fetched if own_page else None)
    except NoFeed as exc:
        for prefix, _count in exc.prefixes[:1]:
            page = fetched if own_page else replace(fetch_one(client, fetched.url, resolver=resolver),
                                                    url=fetched.url)
            try:
                parsed = parse_page(page.body, page.final_url or page.url, check_prefix(prefix), page.content_type)
            except (NotAFeed, ValueError):
                break
            log.info("%s has no feed: its links under %s are watched as its posts (feeds.db)", fetched.url, prefix)
            return replace(page, error="", etag="", last_modified="", moved_to=""), parsed, ("", prefix)
        return replace(fetched, error=f"{reason}, and no feed found behind it"), None, ("", "")
    if found.url != fetched.url:
        log.info("%s is a web page: its feed is %s, read from now on (feeds.db)", fetched.url, found.url)
    return (replace(fetched, error="", etag="", last_modified="", moved_to=""), found.parsed,
            ("" if found.url == fetched.url else found.url, ""))


def listed(config_path: str | Path = "sources.yaml") -> bool:
    """Whether rss.md or yt.md lists any feed (the brief is then a "Daily brief", with the feeds' block when there is news)."""
    return bool(read_feeds(feed_paths(config_path)))


def announcement(config_path: str | Path, tz: ZoneInfo) -> Announcement:
    """What the next brief says about the feeds (nothing if no feed is listed or none was ever fetched)."""
    paths = feed_paths(config_path)
    feeds = read_feeds(paths)
    if not feeds or not paths.db.exists():
        return Announcement()
    store = FeedStore(paths.db)
    return prepare(store.pending(), feeds, store.feed_rows(), tz)


def commit(config_path: str | Path, announced: Announcement, now: datetime | None = None) -> None:
    """Mark what a written brief announced and queued, so the next brief doesn't say it again."""
    if not announced.announced:
        return
    FeedStore(feed_paths(config_path).db).mark(announced.announced, announced.queued,
                                               now or datetime.now(timezone.utc))
