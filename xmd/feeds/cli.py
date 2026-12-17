"""`xmd feeds ...`: the feeds from a terminal. None of it needs the X key.

    xmd feeds list                       what rss.md lists, with each feed's last fetch
    xmd feeds fetch                      fetch them now (a brief fetches them itself; this is for checking)
    xmd feeds brief                      fetch them, then write the feeds and YouTube briefs (--no-fetch: write only)
    xmd feeds add https://example.org    find the feed behind an address, show its latest titles, add it to rss.md
    xmd feeds import-opml subs.opml      the rss.md lines for another reader's export (--write to add them)
"""

from __future__ import annotations

import sys
from pathlib import Path

from ..core import listfile
from ..core.locks import Busy, brief_lock
from .config import FeedPaths, feed_paths, read_feeds
from .discover import NoFeed, discover, watch_page
from .page import check_prefix
from .fetch import new_client
from .opml import opml_lines
from .briefs import write_briefs
from .run import update
from .store import FeedStore


def add_parser(sub) -> None:
    p = sub.add_parser("feeds", help="the feeds of sources/rss.md (Substack, blogs, RSS, YouTube)")
    feeds = p.add_subparsers(dest="feeds_command", required=True)
    feeds.add_parser("list", help="the feeds rss.md and yt.md list, with their last fetch")
    feeds.add_parser("fetch", help="fetch the feeds now")
    p_brief = feeds.add_parser("brief", help="fetch the feeds, then write the feeds and YouTube briefs")
    p_brief.add_argument("--no-fetch", action="store_true", help="write the briefs from what was fetched already")
    p_add = feeds.add_parser("add", help="find the feed behind an address and add it to rss.md")
    p_add.add_argument("address", help="a site, a feed, substack:NAME or youtube:UC...")
    p_add.add_argument("--name", default="", help="the name the brief credits it to (default: the feed's title)")
    p_add.add_argument("--group", default="", help="the `## group` to add it under")
    p_add.add_argument("--yes", action="store_true", help="add it without asking")
    p_add.add_argument("--page", default="", metavar="PREFIX",
                       help="the site has no feed: watch the page, its posts being its links under PREFIX (/Post/)")
    p_opml = feeds.add_parser("import-opml", help="rss.md lines for an OPML export (Feedly, Inoreader...)")
    p_opml.add_argument("file", type=Path)
    p_opml.add_argument("--write", action="store_true", help="add them to rss.md (default: only print them)")


def _list(paths: FeedPaths) -> int:
    feeds = read_feeds(paths)
    if not feeds:
        print(f"no feeds: list them in {paths.feed_list} or {paths.yt_list} (docs/usage.md#feeds)")
        return 0
    rows = FeedStore(paths.db).feed_rows() if paths.db.exists() else {}
    for feed in feeds:
        row = rows.get(feed.url)
        name = feed.name or (row["title"] if row else "") or feed.url
        if row is None or not row["last_fetch_at"]:
            state = "never fetched"
        elif row["last_status"] == "error":
            state = f"FAILED {row['last_fetch_at']}: {row['last_error']} ({row['failures']} in a row)"
        else:
            state = f"ok {row['last_fetch_at']}" + (" (unchanged)" if row["last_status"] == "not-modified" else "")
        extra = f" [{feed.group}]" if feed.group else ""
        moved = f"\n    moved to {row['moved_to']}: update rss.md" if row and row["moved_to"] else ""
        found = (f"\n    a web page: its feed {row['found_url']} is read" if row and row["found_url"] else
                 f"\n    a web page with no feed: its links under {row['found_page']} are watched as its posts"
                 if row and row["found_page"] else "")
        print(f"{name}{extra}\n    {feed.url}\n    {state}{found}{moved}")
    return 0


def _with_lock(paths: FeedPaths, action) -> int:
    try:
        with brief_lock(paths.digests, wait=5):
            return action()
    except Busy:
        print("a brief is being made: try again in a few minutes", file=sys.stderr)
        return 75


def _fetch(config: str, paths: FeedPaths) -> int:
    def go() -> int:
        report = update(config)
        print(report.line())
        for failed in report.failed:
            print(f"  {failed}")
        return 1 if report.failed else 0
    return _with_lock(paths, go)


def _brief(args, paths: FeedPaths) -> int:
    def go() -> int:
        code = 0
        if not args.no_fetch:
            report = update(args.config)
            print(report.line())
            for failed in report.failed:
                print(f"  {failed}")
        written, failed = write_briefs(args.config)
        for done in written:
            print(done.line())
        for why in failed:
            print(f"not written, shown again next time: {why}", file=sys.stderr)
            code = 1
        if not written and not failed:
            print("nothing new: no feeds or YouTube brief written")
        return code
    return _with_lock(paths, go)


def _add(args, paths: FeedPaths) -> int:
    try:
        prefix = check_prefix(args.page) if args.page else ""
    except ValueError as exc:
        print(f"--page: {exc}", file=sys.stderr)
        return 2
    with new_client() as client:
        try:
            found = watch_page(args.address, prefix, client) if prefix else discover(args.address, client)
        except NoFeed as exc:
            print(f"{args.address}: {exc}", file=sys.stderr)
            if exc.prefixes:
                best = exc.prefixes[0][0]
                print("its own links mostly start with: " + ", ".join(f"{p} ({n})" for p, n in exc.prefixes)
                      + f"\nto watch the page instead: xmd feeds add {args.address} --page {best}", file=sys.stderr)
            return 1
    print(f"{found.title or 'untitled feed'}\n    {found.url}" + (f"  (page, posts under {found.page})" if found.page else ""))
    for title in found.latest:
        print(f"    - {title}")
    if found.url in {f.url for f in read_feeds(paths)}:
        print("already listed")
        return 0
    name = " ".join(args.name.translate(str.maketrans("|/#\"", "    ")).split())
    line = found.url + (f" | page:{found.page}" if found.page else "") + (f" | name:{name}" if name else "")
    if not args.yes:
        if not sys.stdin.isatty():
            print("not added: run again with --yes to add it", file=sys.stderr)
            return 1
        if input(f"Add `{line}` to {paths.feed_list}? [y/N] ").strip().lower() not in ("y", "yes"):
            print("not added")
            return 0

    def write() -> int:
        text, newline, bom = listfile.read_text(paths.feed_list)
        paths.feed_list.parent.mkdir(parents=True, exist_ok=True)
        listfile.write_text(paths.feed_list, listfile.add_line(text, line, args.group), newline, bom)
        print(f"added to {paths.feed_list}")
        return 0
    return _with_lock(paths, write)


def _import(args, paths: FeedPaths) -> int:
    try:
        lines = opml_lines(args.file.read_bytes(), {f.url for f in read_feeds(paths)})
    except (OSError, ValueError, SyntaxError) as exc:  # defusedxml's refusals are ValueErrors; bad XML a SyntaxError
        print(f"{args.file}: not a readable OPML file ({type(exc).__name__})", file=sys.stderr)
        return 1
    if not lines:
        print("nothing new in that file")
        return 0
    print("\n".join(lines))
    if not args.write:
        print(f"\n(printed only: --write adds these {sum(1 for l in lines if l and not l.startswith('##'))} feeds"
              f" to {paths.feed_list})")
        return 0

    def write() -> int:
        text, newline, bom = listfile.read_text(paths.feed_list)
        text = text.rstrip("\n") + "\n" if text.strip() else ""
        paths.feed_list.parent.mkdir(parents=True, exist_ok=True)
        listfile.write_text(paths.feed_list, text + "\n".join(lines).lstrip("\n") + "\n", newline, bom)
        print(f"added to {paths.feed_list}")
        return 0
    return _with_lock(paths, write)


def run(args) -> int:
    paths = feed_paths(args.config)
    if args.feeds_command == "list":
        return _list(paths)
    if args.feeds_command == "fetch":
        return _fetch(args.config, paths)
    if args.feeds_command == "brief":
        return _brief(args, paths)
    if args.feeds_command == "add":
        return _add(args, paths)
    return _import(args, paths)
