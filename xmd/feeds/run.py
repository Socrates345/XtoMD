"""The feeds' two moments in a brief's life: fetch (make_brief.py, or `xmd feeds fetch`), then announce and mark
(assemble_brief.py, once the brief file exists: what a brief failed to write is shown again next time).

Nothing here needs the X key, and nothing here may stop a brief: a feed that fails is reported, and the X part goes
on.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from .announce import Announcement, prepare
from .config import feed_paths, read_feed_list
from .fetch import RUN_SECONDS, fetch_many
from .net import Resolver, resolve
from .page import parse_page
from .parse import NotAFeed, parse_feed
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
    """Fetch the feeds rss.md lists that are due, and store what they hold. No rss.md: nothing at all happens (no
    feeds.db is made)."""
    now = now or datetime.now(timezone.utc)
    paths = feed_paths(config_path)
    feeds = read_feed_list(paths.feed_list)
    report = UpdateReport(listed=len(feeds))
    if not feeds:
        return report
    store = FeedStore(paths.db)
    store.sync(feeds, now)
    due = store.due(feeds, now)
    report.asked = len(due)
    pages = {f.url: f.page for f in feeds if f.page}  # watched web pages: their links, not a feed, are the posts
    results = fetch_many([(r["url"], r["etag"], r["last_modified"]) for r in due], client, resolver, run_seconds)
    for fetched in results.values():
        parsed = None
        if fetched.status == "ok":
            try:
                where = fetched.final_url or fetched.url
                parsed = (parse_page(fetched.body, where, pages[fetched.url], fetched.content_type)
                          if fetched.url in pages else parse_feed(fetched.body, where, fetched.content_type))
            except NotAFeed as exc:
                fetched.error = str(exc)
        elif fetched.status == "not-modified":
            report.unchanged += 1
        report.new += store.record(fetched, parsed, now)
        if fetched.status == "error" or (fetched.status == "ok" and parsed is None):
            report.failed.append(f"{fetched.url}: {fetched.error or 'not a feed'}")
    store.forget(now)
    return report


def listed(config_path: str | Path = "sources.yaml") -> bool:
    """Whether rss.md lists any feed (the brief is then a "Daily brief", with the feeds' block when there is news)."""
    return bool(read_feed_list(feed_paths(config_path).feed_list))


def announcement(config_path: str | Path, tz: ZoneInfo) -> Announcement:
    """What the next brief says about the feeds (nothing if no feed is listed or none was ever fetched)."""
    paths = feed_paths(config_path)
    feeds = read_feed_list(paths.feed_list)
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
