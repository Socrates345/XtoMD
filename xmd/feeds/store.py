"""feeds.db: the feeds' own SQLite file, next to xmd.db and apart from it.

Apart, because the two forget differently: xmd.db drops tweets after 30 days, but a feed lists the same posts for
months, and a post forgotten while its feed still lists it would come back as new. Here a post is kept as long as its
feed lists it, and 90 days more. The schema has a version (`PRAGMA user_version`) and each change gets a step in
_MIGRATIONS, so a database made by an older version is brought up to date when it is opened, never rebuilt.

What "new" means (see announce.py): a post seen for the first time and not announced yet. A feed fetched for the
first time does not flood the brief with its back catalogue: only what it published in the last day counts as new,
the rest is marked as baseline, seen but never announced. Neither is a post first seen long after it was published
(a feed that re-lists an old post, or one added back to the list).
"""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .config import Feed
from .fetch import Fetched
from .parse import Entry, Parsed

FIRST_FETCH_HOURS = 24  # on a feed's first fetch, what it published within this counts as new
STALE_DAYS = 7  # a post first seen when it was already older than this is never announced
FORGET_DAYS = 90  # a post its feed no longer lists, and a feed no longer in rss.md, are forgotten after this
BACKOFF_HOURS = 1  # a failing feed is next asked after 1, 2, 4... hours
MAX_BACKOFF_DAYS = 7
MAX_RETRY_AFTER_DAYS = 7  # a Retry-After further out than this is read as this

_MIGRATIONS = [
    """
    CREATE TABLE feeds (
        id INTEGER PRIMARY KEY,
        url TEXT NOT NULL UNIQUE,         -- as listed in rss.md
        title TEXT NOT NULL DEFAULT '',   -- the feed's own, as last fetched
        site_url TEXT NOT NULL DEFAULT '',
        platform TEXT NOT NULL DEFAULT '',
        etag TEXT NOT NULL DEFAULT '',
        last_modified TEXT NOT NULL DEFAULT '',
        moved_to TEXT NOT NULL DEFAULT '',  -- where every redirect was permanent: the address to list instead
        last_fetch_at TEXT,
        last_ok_at TEXT,
        last_status TEXT NOT NULL DEFAULT '',  -- ok | not-modified | error
        last_error TEXT NOT NULL DEFAULT '',
        failures INTEGER NOT NULL DEFAULT 0,   -- in a row
        next_fetch_at TEXT,                    -- not asked before this (backoff, Retry-After)
        fetched_once INTEGER NOT NULL DEFAULT 0,
        listed_at TEXT NOT NULL                -- last time rss.md listed it
    );
    CREATE TABLE entries (
        id INTEGER PRIMARY KEY,
        feed_id INTEGER NOT NULL REFERENCES feeds(id) ON DELETE CASCADE,
        key TEXT NOT NULL,
        url TEXT NOT NULL DEFAULT '',
        canonical_url TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL DEFAULT '',
        subtitle TEXT NOT NULL DEFAULT '',
        author TEXT NOT NULL DEFAULT '',
        published TEXT,
        first_seen TEXT NOT NULL,
        last_seen TEXT NOT NULL,
        baseline INTEGER NOT NULL DEFAULT 0,   -- seen, never to be announced
        announced_at TEXT,                     -- shown in a brief
        queued_at TEXT,                        -- written to a Read later fragment
        UNIQUE (feed_id, key)
    );
    CREATE INDEX entries_canonical ON entries (canonical_url);
    CREATE INDEX entries_pending ON entries (announced_at, baseline);
    """,
    # rss.md may list a site's page: the feed found behind it at fetch time (run.py), asked instead from then on
    "ALTER TABLE feeds ADD COLUMN found_url TEXT NOT NULL DEFAULT ''",
    # a site with no feed at all: its page is watched, its links under this path being its posts (page.py)
    "ALTER TABLE feeds ADD COLUMN found_page TEXT NOT NULL DEFAULT ''",
]


def _iso(when: datetime | None) -> str | None:
    return when.astimezone(timezone.utc).isoformat(timespec="seconds") if when else None


def _when(text: str | None) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


class FeedStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        with self._connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            for step, script in enumerate(_MIGRATIONS[version:], start=version + 1):
                db.executescript(f"BEGIN; {script}; PRAGMA user_version = {step}; COMMIT;")

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    # --- the list

    def sync(self, feeds: list[Feed], now: datetime) -> None:
        """Record which feeds rss.md lists now (a new one gets its row; the others their `listed_at`)."""
        with self._connect() as db:
            for feed in feeds:
                db.execute("INSERT INTO feeds (url, platform, listed_at) VALUES (?, ?, ?) "
                           "ON CONFLICT (url) DO UPDATE SET listed_at = excluded.listed_at",
                           (feed.url, feed.platform, _iso(now)))

    def due(self, feeds: list[Feed], now: datetime) -> list[sqlite3.Row]:
        """The rows of `feeds` that may be asked now (not held back by a backoff or a Retry-After), the one asked
        longest ago first (never asked before all): what one run had no time for opens the next."""
        urls = [f.url for f in feeds]
        with self._connect() as db:
            rows = db.execute(f"SELECT * FROM feeds WHERE url IN ({','.join('?' * len(urls))})"
                              " ORDER BY last_fetch_at, id", urls).fetchall()
        return [r for r in rows if not r["next_fetch_at"] or _when(r["next_fetch_at"]) <= now]

    def found_feed(self, url: str, found_url: str, found_page: str = "") -> None:
        """Record what was found behind the page rss.md lists as `url`: its feed (`found_url`), or, with no feed, the
        path its posts' links start with (`found_page`); "" for both to forget them. The validators go: they were
        the page's."""
        with self._connect() as db:
            db.execute("UPDATE feeds SET found_url = ?, found_page = ?, etag = '', last_modified = '' WHERE url = ?",
                       (found_url, found_page, url))

    def feed_rows(self) -> dict[str, sqlite3.Row]:
        with self._connect() as db:
            return {r["url"]: r for r in db.execute("SELECT * FROM feeds")}

    # --- a fetch

    def record(self, fetched: Fetched, parsed: Parsed | None, now: datetime) -> int:
        """Save one feed's fetch: its status, and the posts of `parsed` (None: nothing new to read). Returns how
        many posts were seen for the first time."""
        with self._connect() as db:
            row = db.execute("SELECT * FROM feeds WHERE url = ?", (fetched.url,)).fetchone()
            if row is None:
                return 0
            ok = fetched.status in ("ok", "not-modified") and (parsed is not None or fetched.status == "not-modified")
            failures = 0 if ok else row["failures"] + 1
            wait = None
            if fetched.retry_after is not None:
                wait = timedelta(seconds=min(fetched.retry_after, MAX_RETRY_AFTER_DAYS * 86400))
            elif not ok:
                wait = min(timedelta(hours=BACKOFF_HOURS * 2 ** (failures - 1)), timedelta(days=MAX_BACKOFF_DAYS))
            db.execute(
                "UPDATE feeds SET last_fetch_at = ?, last_status = ?, last_error = ?, failures = ?, next_fetch_at = ?,"
                " last_ok_at = COALESCE(?, last_ok_at), moved_to = ?, etag = ?, last_modified = ?,"
                " title = COALESCE(NULLIF(?, ''), title), site_url = COALESCE(NULLIF(?, ''), site_url),"
                " platform = COALESCE(NULLIF(platform, ''), ?) WHERE id = ?",
                (_iso(now), fetched.status if ok else "error", "" if ok else (fetched.error or "not a feed"), failures,
                 _iso(now + wait) if wait else None, _iso(now) if ok else None, fetched.moved_to,
                 fetched.etag if ok else row["etag"], fetched.last_modified if ok else row["last_modified"],
                 parsed.title if parsed else "", parsed.site_url if parsed else "",
                 "substack" if parsed and "substack" in parsed.generator.lower() else "", row["id"]))
            if parsed is None:
                return 0
            first_fetch = not row["fetched_once"]
            new = sum(self._entry(db, row["id"], entry, now, first_fetch) for entry in parsed.entries)
            db.execute("UPDATE feeds SET fetched_once = 1 WHERE id = ?", (row["id"],))
            return new

    @staticmethod
    def _entry(db: sqlite3.Connection, feed_id: int, entry: Entry, now: datetime, first_fetch: bool) -> int:
        seen = db.execute("SELECT id FROM entries WHERE feed_id = ? AND key = ?", (feed_id, entry.key)).fetchone()
        if seen is None and entry.canonical_url:  # the same post under a new guid: a feed that changes its ids
            seen = db.execute("SELECT id FROM entries WHERE feed_id = ? AND canonical_url = ?",
                              (feed_id, entry.canonical_url)).fetchone()
        if seen is not None:
            db.execute("UPDATE entries SET last_seen = ? WHERE id = ?", (_iso(now), seen["id"]))
            return 0
        published = entry.published
        if first_fetch:
            baseline = published is None or published < now - timedelta(hours=FIRST_FETCH_HOURS)
        else:
            baseline = published is not None and published < now - timedelta(days=STALE_DAYS)
        db.execute(
            "INSERT INTO entries (feed_id, key, url, canonical_url, title, subtitle, author, published, first_seen,"
            " last_seen, baseline) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (feed_id, entry.key, entry.url, entry.canonical_url, entry.title, entry.subtitle, entry.author,
             _iso(published), _iso(now), _iso(now), int(baseline)))
        return 0 if baseline else 1

    # --- what a brief shows

    def pending(self) -> list[sqlite3.Row]:
        """The posts not announced yet, with their feed's url and title, oldest first."""
        with self._connect() as db:
            return db.execute(
                "SELECT e.*, f.url AS feed_url, f.title AS feed_title FROM entries e JOIN feeds f ON f.id = e.feed_id"
                " WHERE e.announced_at IS NULL AND e.baseline = 0 ORDER BY e.first_seen, e.id").fetchall()

    def mark(self, announced: list[int], queued: list[int], now: datetime) -> None:
        """Record what a brief showed and what its Read later fragment holds. Called once the brief is written."""
        with self._connect() as db:
            db.executemany("UPDATE entries SET announced_at = ? WHERE id = ? AND announced_at IS NULL",
                           [(_iso(now), i) for i in announced])
            db.executemany("UPDATE entries SET queued_at = ? WHERE id = ? AND queued_at IS NULL",
                           [(_iso(now), i) for i in queued])

    def forget(self, now: datetime) -> None:
        cutoff = _iso(now - timedelta(days=FORGET_DAYS))
        with self._connect() as db:
            db.execute("DELETE FROM entries WHERE last_seen < ?", (cutoff,))
            db.execute("DELETE FROM feeds WHERE listed_at < ?", (cutoff,))
