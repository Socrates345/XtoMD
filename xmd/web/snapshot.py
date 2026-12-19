"""What the page shows, as one line of JSON: the VPS prints it (deploy/vps/status-entry.sh), the laptop's `xmd serve`
reads it over SSH and shows it instead of its own state.

The VPS side only reads (read_status opens xmd.db read-only and writes nothing) and needs nothing of the `ui` extra.
The laptop side trusts nothing it is sent: every field is checked for its type and length, and anything else is
refused whole (SnapshotError). Keys stay what they are on the page: whether each is set, never a value.

    python -m xmd.web.snapshot [--config sources.yaml]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from ..core.models import FetchReport
from ..feeds.briefs import OLD_KINDS
from .sources_edit import Listing
from .status import BRIEF_KINDS, KEYS, MAX_BRIEF, BriefInfo, FeedState, Status, read_status

VERSION = 1
MAX_LIST = 512 * 1024  # characters of x.md, rss.md or yt.md
MAX_FIELD = 2000  # characters of any other string
MAX_ITEMS = 5000  # feeds, problems, warnings


class SnapshotError(ValueError):
    """The VPS sent something that is not a snapshot of this version: nothing of it is shown."""


def _listing(listing: Listing) -> dict:
    return {"text": listing.text, "newline": listing.newline, "bom": listing.bom, "sha": listing.sha}


def _feeds(states: list[FeedState]) -> list[dict]:
    return [{"index": f.line.index, "key": f.key, "url": f.url, "title": f.title, "ok": f.ok, "state": f.state,
             "moved_to": f.moved_to} for f in states]


def to_json(status: Status, made_at: datetime | None = None) -> str:
    made_at = made_at or datetime.now().astimezone()
    report = status.x_report
    x = status.briefs.get("x", BriefInfo())
    return json.dumps({
        "version": VERSION,
        "made_at": made_at.isoformat(timespec="seconds"),
        "x_list": _listing(status.x_list),
        "feed_list": _listing(status.feed_list),
        "feeds": _feeds(status.feeds),
        "yt_list": _listing(status.yt_list),
        "channels": _feeds(status.channels),
        "x_fetched_at": status.x_fetched_at,
        "x_report": json.loads(report.to_json()) if report else None,
        # the X brief, as a laptop from before the feeds' own briefs reads it
        "brief_name": x.name,
        "brief_at": x.at,
        "brief_size": x.size,
        "brief_text": x.text,
        "briefs": {kind: {"name": b.name, "at": b.at, "size": b.size, "text": b.text}
                   for kind, b in status.briefs.items()},
        "next_run": status.next_run,
        "running": status.running,
        "keys": {name: bool(ok) for name, ok in status.keys.items()},
    })  # ASCII only: the SSH session's locale cannot garble it


def _str(raw: dict, name: str, most: int = MAX_FIELD) -> str:
    value = raw.get(name)
    if not isinstance(value, str) or len(value) > most:
        raise SnapshotError(f"the VPS sent something unreadable ({name})")
    return value


def _bool(raw: dict, name: str) -> bool:
    value = raw.get(name)
    if not isinstance(value, bool):
        raise SnapshotError(f"the VPS sent something unreadable ({name})")
    return value


def _dict(raw: object, name: str) -> dict:
    if not isinstance(raw, dict):
        raise SnapshotError(f"the VPS sent something unreadable ({name})")
    return raw


def _list(raw: object, name: str) -> list:
    if not isinstance(raw, list) or len(raw) > MAX_ITEMS:
        raise SnapshotError(f"the VPS sent something unreadable ({name})")
    return raw


def _read_listing(raw: object, name: str, path: str) -> Listing:
    raw = _dict(raw, name)
    newline = _str(raw, "newline", 2)
    if newline not in ("\n", "\r\n"):
        raise SnapshotError(f"the VPS sent something unreadable ({name}.newline)")
    sha = _str(raw, "sha", 64)
    if sha and not all(c in "0123456789abcdef" for c in sha):
        raise SnapshotError(f"the VPS sent something unreadable ({name}.sha)")
    return Listing(Path(path), _str(raw, "text", MAX_LIST), newline, _bool(raw, "bom"), sha)


def _read_report(raw: object) -> FetchReport | None:
    if raw is None:
        return None
    raw = _dict(raw, "x_report")
    for name in ("not_found", "failed"):
        for entry in _list(raw.get(name), f"x_report.{name}"):
            if not (isinstance(entry, list) and len(entry) == 2
                    and all(isinstance(part, str) and len(part) <= MAX_FIELD for part in entry)):
                raise SnapshotError(f"the VPS sent something unreadable (x_report.{name})")
    for warning in _list(raw.get("warnings"), "x_report.warnings"):
        if not isinstance(warning, str) or len(warning) > MAX_FIELD:
            raise SnapshotError("the VPS sent something unreadable (x_report.warnings)")
    if not isinstance(raw.get("sources"), int) or isinstance(raw.get("sources"), bool):
        raise SnapshotError("the VPS sent something unreadable (x_report.sources)")
    report = FetchReport.from_json(json.dumps(raw))
    if report is None:
        raise SnapshotError("the VPS sent something unreadable (x_report)")
    return report


def _read_feeds(raw: object, name: str, listing: Listing) -> list[FeedState]:
    lines = {line.index: line for line in listing.lines}
    states = []
    for feed in _list(raw, name):
        feed = _dict(feed, name)
        index = feed.get("index")
        ok = feed.get("ok")
        if not isinstance(index, int) or index not in lines or not (ok is None or isinstance(ok, bool)):
            raise SnapshotError(f"the VPS sent something unreadable ({name})")
        states.append(FeedState(lines[index], _str(feed, "key"), _str(feed, "url"), _str(feed, "title"), ok,
                                _str(feed, "state"), _str(feed, "moved_to")))
    return states


def _brief(raw: dict, prefix: str) -> BriefInfo:
    """One brief's fields (`<prefix>name`, `<prefix>at`, ...) of `raw`; a VPS from before the reading page sends
    no text."""
    text = _str(raw, f"{prefix}text", MAX_BRIEF + 100) if f"{prefix}text" in raw else ""
    return BriefInfo(_str(raw, f"{prefix}name"), _str(raw, f"{prefix}at"), _str(raw, f"{prefix}size"), text)


def _read_briefs(raw: dict) -> dict[str, BriefInfo]:
    """The newest brief of each kind; a VPS from before the feeds' own briefs sends only the X one, flat."""
    if "briefs" not in raw:
        x = _brief(raw, "brief_")
        return {"x": x} if x.name else {}
    briefs = {OLD_KINDS.get(kind, kind): brief for kind, brief in _dict(raw["briefs"], "briefs").items()}
    if any(kind not in BRIEF_KINDS for kind in briefs):
        raise SnapshotError("the VPS sent something unreadable (briefs)")
    return {kind: _brief(_dict(briefs[kind], f"briefs.{kind}"), "")
            for kind in BRIEF_KINDS if kind in briefs}


def from_json(text: str) -> tuple[Status, datetime]:
    """The Status the VPS sent, and when it made it; SnapshotError for anything that is not exactly that."""
    try:
        raw = json.loads(text)
    except (ValueError, RecursionError):
        raise SnapshotError("the VPS sent something unreadable (not JSON)") from None
    raw = _dict(raw, "snapshot")
    if raw.get("version") != VERSION:
        raise SnapshotError("the VPS runs another version of XtoMD: update its code (docs/remote.md)")
    try:
        made_at = datetime.fromisoformat(_str(raw, "made_at", 40))
    except ValueError:
        raise SnapshotError("the VPS sent something unreadable (made_at)") from None
    no_list = {"text": "", "newline": "\n", "bom": False, "sha": ""}  # a VPS from before yt.md sends none
    status = Status(x_list=_read_listing(raw.get("x_list"), "x_list", "x.md"),
                    feed_list=_read_listing(raw.get("feed_list"), "feed_list", "rss.md"),
                    yt_list=_read_listing(raw.get("yt_list", no_list), "yt_list", "yt.md"))
    status.feeds = _read_feeds(raw.get("feeds"), "feeds", status.feed_list)
    status.channels = _read_feeds(raw.get("channels", []), "channels", status.yt_list)
    status.x_report = _read_report(raw.get("x_report"))
    for name in ("x_fetched_at", "next_run"):
        setattr(status, name, _str(raw, name))
    status.running = _bool(raw, "running")
    status.briefs = _read_briefs(raw)
    keys = _dict(raw.get("keys"), "keys")
    status.keys = {name: keys[name] for name in KEYS if isinstance(keys.get(name), bool)}
    return status, made_at


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m xmd.web.snapshot", description=__doc__.splitlines()[0])
    parser.add_argument("--config", default="sources.yaml", help="path to sources.yaml")
    args = parser.parse_args(argv)
    try:
        status = read_status(args.config)
    except ValueError as exc:  # a config error, said in one line
        print(f"config error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(to_json(status) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
