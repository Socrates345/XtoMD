"""What the page shows, read fresh for each view and never written: the last X fetch and its report, each feed's
last fetch, the newest brief of each kind (X, feeds, YouTube) and its size line, when the timer runs next, whether a
brief is being made, and whether each key is set (never what it is)."""

from __future__ import annotations

import re
import sqlite3
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ..core.config import (TWEETAPI_API_KEY_ENV_VAR, X_API_KEY_ENV_VAR, read_digest_dir, read_sources_dir, read_storage,
                            read_timezone, read_x_key)
from ..core.envfile import keys_set
from ..core.locks import is_running
from ..core.models import FetchReport
from ..feeds.briefs import kind_of
from ..feeds.config import expand, expand_channel, platform_of
from ..feeds.store import FeedStore
from ..summary.engine import API_KEY_ENV_VAR
from .sources_edit import Line, Listing, read_listing

TIMER = "xmd-brief.timer"
MAX_BRIEF = 1_500_000  # characters (briefs measured up to ~1 MB) of the newest brief the page shows; a longer one is cut, and says so
KEYS = (X_API_KEY_ENV_VAR, TWEETAPI_API_KEY_ENV_VAR, API_KEY_ENV_VAR)
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
BRIEF_KINDS = {"x": "X", "feeds": "Feeds", "youtube": "YouTube"}  # kind -> its name on the page, in the page's order


@dataclass
class BriefInfo:
    """The newest brief of one kind."""
    name: str = ""
    at: str = ""  # "YYYY-MM-DD HH:MM" on the page's clock
    size: str = ""  # its size line, links and bold taken out
    text: str = ""  # the brief itself, for its reading page (MAX_BRIEF characters at most)


@dataclass
class FeedState:
    line: Line  # its line of rss.md
    key: str  # as rss.md writes it
    url: str
    title: str
    ok: bool | None  # None: never fetched
    state: str
    moved_to: str = ""

    @property
    def kind(self) -> str:
        """What the page says the feed is: substack, youtube or website (any other feed or watched page)."""
        return platform_of(self.url) or "website"

    @property
    def section(self) -> str:
        """The page's sub-section for it: its `## group`, else its kind (website, substack, youtube), so none is left loose."""
        return self.line.group or self.kind

    @property
    def handle(self) -> str:
        """Its short name, shown after an "@" as for X: the Substack's name, the channel's title (else its id), or
        the site's host."""
        host = (urlsplit(self.url).hostname or "").lower()
        if self.kind == "substack" and host.endswith(".substack.com"):
            return host.removesuffix(".substack.com")
        if self.kind == "youtube":
            path = unquote(urlsplit(self.url).path)
            return path[2:] if path.startswith("/@") else self.title or self.url.rpartition("channel_id=")[2]
        return host.removeprefix("www.") or self.key.lstrip("@")  # a line the list could not read: as written


@dataclass
class Status:
    x_list: Listing
    feed_list: Listing
    yt_list: Listing = field(default_factory=lambda: Listing(Path("yt.md"), "", "\n", False, ""))  # none: empty
    feeds: list[FeedState] = field(default_factory=list)
    channels: list[FeedState] = field(default_factory=list)  # yt.md's
    x_fetched_at: str = ""
    x_report: FetchReport | None = None
    briefs: dict[str, BriefInfo] = field(default_factory=dict)  # kind (BRIEF_KINDS) -> its newest brief, if any
    next_run: str = ""
    running: bool = False
    keys: dict[str, bool] = field(default_factory=dict)

    @property
    def latest_at(self) -> str:
        """When the newest brief of any kind was written ("" with none)."""
        return max((b.at for b in self.briefs.values()), default="")


def _meta(db: Path) -> dict[str, str]:
    """xmd.db's meta table, opened read-only: the page never writes to the brief's database."""
    if not db.exists():
        return {}
    try:
        conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
        try:
            return dict(conn.execute("SELECT key, value FROM meta WHERE key IN ('last_run_at', 'last_fetch_report')"))
        finally:
            conn.close()
    except sqlite3.Error:
        return {}


def next_run(run=subprocess.run) -> str:
    """When systemd runs the brief next, as it says it ("" without systemd or the timer)."""
    try:
        done = run(["systemctl", "show", TIMER, "-P", "NextElapseUSecRealtime"], capture_output=True, text=True,
                   timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def _newest_briefs(digests: Path, tz: tzinfo) -> dict[str, BriefInfo]:
    """The newest brief of each kind (by file name: xmd/feeds/briefs.py), with its size line and text."""
    found = sorted(digests.glob("*-brief*.md"), key=lambda p: p.stat().st_mtime) if digests.exists() else []
    newest = {kind_of(path.name): path for path in found}  # the last of each kind wins
    out = {}
    for kind in BRIEF_KINDS:
        if kind not in newest:
            continue
        path = newest[kind]
        with path.open(encoding="utf-8", errors="replace") as f:
            head = [next(f, "") for _ in range(3)]
            f.seek(0)
            text = f.read(MAX_BRIEF + 1)
        size = head[2].strip() if head[2].startswith("**") else ""
        size = _LINK.sub(r"\1", size).replace("**", "")
        at = datetime.fromtimestamp(path.stat().st_mtime, tz).strftime("%Y-%m-%d %H:%M")
        if len(text) > MAX_BRIEF:
            text = text[:MAX_BRIEF] + "\n\n*(cut here: the brief is longer than this page shows)*\n"
        out[kind] = BriefInfo(path.name, at, size, text)
    return out


def local_time(stored: str, tz: tzinfo) -> str:
    """A stored time (ISO, UTC) as "YYYY-MM-DD HH:MM" on the page's clock `tz` (sources.yaml's `timezone:`); one
    without an offset is taken as UTC, one that is not a time is shown as it is."""
    try:
        when = datetime.fromisoformat(stored)
    except ValueError:
        return stored[:16].replace("T", " ")
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def next_run_on(text: str, tz: tzinfo) -> str:
    """systemd's "Tue 2026-12-16 18:00:00 CET", which is on this machine's own clock, as "YYYY-MM-DD HH:MM" on `tz`;
    shown as systemd says it when it is not in that form, or its zone is not this machine's at that time."""
    words = text.split()
    try:
        naive = datetime.strptime(" ".join(words[:3]), "%a %Y-%m-%d %H:%M:%S")
    except ValueError:
        return text
    when = naive.astimezone()  # a naive time is read on this machine's clock
    if len(words) != 4 or words[3] != when.tzname():
        return text
    return when.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def _feed_states(listing: Listing, db: Path, tz: tzinfo, youtube: bool = False) -> list[FeedState]:
    rows = FeedStore(db).feed_rows() if db.exists() else {}
    states = []
    for line in listing.lines:
        url = (expand_channel(line.key) if youtube else expand(line.key)) or ""
        if not url:  # skipped by the fetch too (with a warning in its log): say so rather than "never fetched"
            what = "a YouTube channel" if youtube else "a feed address"
            states.append(FeedState(line, line.key, url, "", False, f"not read: not {what}"))
            continue
        row = rows.get(url)
        if row is None or not row["last_fetch_at"]:
            states.append(FeedState(line, line.key, url, "", None, "never fetched"))
            continue
        failed = row["last_status"] == "error"
        at = local_time(row["last_fetch_at"], tz)
        state = f"failed {at}: {row['last_error']}" if failed else f"ok {at}"
        if row["found_url"]:  # rss.md lists a web page: the feed found behind it is the one read
            state += f" · feed found at {row['found_url']}"
        elif row["found_page"]:  # no feed at all: the page's links under this path are its posts
            state += f" · no feed: watching its links under {row['found_page']}"
        states.append(FeedState(line, line.key, url, row["title"] or "", not failed, state, row["moved_to"] or ""))
    return states


def read_status(config: str | Path, run=subprocess.run) -> Status:
    config = Path(config)
    sources = read_sources_dir(config)
    digests = read_digest_dir(config)
    storage = read_storage(config)
    status = Status(x_list=read_listing(sources / "x.md"), feed_list=read_listing(sources / "rss.md"),
                    yt_list=read_listing(sources / "yt.md"))
    tz = read_timezone(config)
    status.feeds = _feed_states(status.feed_list, storage.with_name("feeds.db"), tz)
    status.channels = _feed_states(status.yt_list, storage.with_name("feeds.db"), tz, youtube=True)
    meta = _meta(storage)
    status.x_fetched_at = local_time(meta["last_run_at"], tz) if meta.get("last_run_at") else ""
    status.x_report = FetchReport.from_json(meta.get("last_fetch_report", ""))
    status.briefs = _newest_briefs(digests, tz)
    status.next_run = next_run_on(next_run(run), tz)
    status.running = is_running(digests)
    # only the key of the X backend in use (the other one is not needed), set in the environment, .env or sources.yaml
    x_key, x_key_in_yaml = read_x_key(config)
    status.keys = keys_set(config.resolve().parent / ".env", (x_key, API_KEY_ENV_VAR))
    status.keys[x_key] = status.keys[x_key] or x_key_in_yaml
    return status
