"""The feeds' own daily briefs, apart from the X brief: one for the posts of rss.md's feeds (news to read), one for
the videos of the YouTube channels (yt.md's, and any YouTube feed rss.md lists). No LLM: each is a dated list.

    digests/2026-12-17-6pm-feeds-brief.md        # Feeds brief — 2026-12-17, then "## 📰 New to read — N"
    digests/2026-12-17-6pm-youtube-brief.md      # YouTube brief — 2026-12-17, then "## 📺 New to watch — N"
    digests/.readlater/2026-12-17-6pm-feeds-readlater.md    the run's new links for Read later (only with some)

A brief is written only when its kind has something new, and never replaces another (`...-brief-2.md`). What it
shows is marked as said only once it (and its fragment) is written: one that fails is shown again next time. The
names end in `-brief.md` like the X brief's, so deploy/ (brief.sh, pull, verify.sh) carries them as it carries that
one. The fragments are for deploy/ only, hence the hidden folder: on the phone each is added to the one
feeds-readlater.md or youtube-readlater.md waiting in 1_unverified (deploy/readlater.sh).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..core.config import read_timezone
from ..summary.brief import brief_stamp
from .announce import HEADING, Announcement, prepare
from .config import Feed, feed_paths, platform_of, read_feeds
from .store import FeedStore

FEEDS, YOUTUBE = "feeds", "youtube"
KINDS = {  # kind -> (title, block heading, what one source is called)
    FEEDS: ("Feeds brief", HEADING, "feed"),
    YOUTUBE: ("YouTube brief", "## 📺 New to watch", "channel"),
}
READLATER_DIR = ".readlater"  # in the digests folder (deploy/brief.sh and vps/ssh-entry.sh look there)
_KIND = re.compile(rf"-({'|'.join(KINDS)})-brief(?:-\d+)?\.md")


def kind_of(name: str) -> str:
    """Which brief a file is, from its name: "feeds", "youtube", or "x" (any other `*-brief*.md`)."""
    m = _KIND.search(name)
    return m.group(1) if m else "x"


def feed_kind(feed: Feed) -> str:
    """The brief a feed's posts go to: YouTube's for a channel, wherever it is listed; the feeds brief otherwise."""
    return YOUTUBE if (feed.platform or platform_of(feed.url)) == "youtube" else FEEDS


def unused(path: Path) -> Path:
    """`path`, or when a file is there already, the first of `...-2.md`, `...-3.md` that isn't: a brief never
    replaces an earlier one."""
    k = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}-{k}{path.suffix}")
        k += 1
    return candidate


def readlater_path(brief: Path) -> Path:
    """The Read later fragment of a brief, in `.readlater/` beside it: its `-brief` becomes `-readlater`
    (`...-feeds-brief-2.md` -> `.readlater/...-feeds-readlater-2.md`)."""
    m = re.fullmatch(r"(.*)-brief(-\d+)?\.md", brief.name)
    name = f"{m.group(1)}-readlater{m.group(2) or ''}.md" if m else f"{brief.stem}-readlater.md"
    return unused(brief.parent / READLATER_DIR / name)


def write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def render(kind: str, announced: Announcement, now: datetime) -> str:
    """The brief's markdown: its title, a size line (as the X brief's second line, which the web UI shows), then
    the block."""
    title, _heading, source = KINDS[kind]
    n = announced.sources
    size = f"**{announced.shown} new from {n} {source}{'' if n == 1 else 's'}**"
    return "\n".join([f"# {title} — {now:%Y-%m-%d}", "", size, "", *announced.block]) + "\n"


@dataclass
class Written:
    kind: str
    shown: int
    brief: Path
    fragment: Path | None = None
    queued: int = 0

    def line(self) -> str:
        return (f"{self.kind}: {self.shown} new in {self.brief.name}"
                + (f", {self.queued} for Read later in {self.fragment.name}" if self.fragment else ""))


def write_briefs(config_path: str | Path = "sources.yaml", now: datetime | None = None,
                 kinds: tuple[str, ...] = tuple(KINDS)) -> tuple[list[Written], list[str]]:
    """Write the feeds brief and the YouTube brief for what is new in feeds.db, and mark it as said: (what was
    written, why a kind failed). Nothing is written for a kind with nothing new (nor without any feed listed, or
    never fetched). Each kind on its own: one that fails costs the other nothing, and is said again next time."""
    paths = feed_paths(config_path)
    feeds = read_feeds(paths)
    if not feeds or not paths.db.exists():
        return [], []
    tz = read_timezone(config_path)
    now = (now or datetime.now(timezone.utc)).astimezone(tz)
    store = FeedStore(paths.db)
    pending, rows = store.pending(), store.feed_rows()
    written: list[Written] = []
    failed: list[str] = []
    for kind in kinds:
        mine = [f for f in feeds if feed_kind(f) == kind]
        if not mine:
            continue
        try:
            announced = prepare(pending, mine, rows, tz, heading=KINDS[kind][1])
            if announced.shown:
                paths.digests.mkdir(parents=True, exist_ok=True)
                out = unused(paths.digests / f"{brief_stamp(now, kind, tz)}-brief.md")
                write_atomic(out, render(kind, announced, now))
                done = Written(kind, announced.shown, out)
                if announced.fragment:
                    done.fragment = readlater_path(out)
                    done.fragment.parent.mkdir(exist_ok=True)
                    done.queued = len(announced.fragment)
                    write_atomic(done.fragment, "\n".join(announced.fragment) + "\n")
                written.append(done)
            if announced.announced:  # shown, or only filtered out: either way said once
                store.mark(announced.announced, announced.queued, now.astimezone(timezone.utc))
        except Exception as exc:  # noqa: BLE001  (the other kind's brief is still written)
            failed.append(f"{kind}: {type(exc).__name__}: {str(exc)[:120]}")
    return written, failed
