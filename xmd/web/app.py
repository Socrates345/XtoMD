"""The page and its forms. No JavaScript: every action is a plain form, answered with a redirect to the page and a
message picked from a fixed list (nothing typed is ever echoed back into a URL)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup
from starlette.applications import Starlette
from starlette.requests import ClientDisconnect, Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.routing import Route

from ..core.config import read_digest_dir, read_timezone
from ..core.locks import Busy, is_running
from ..feeds.config import expand_channel
from ..feeds.discover import NoFeed, discover, watch_page
from ..feeds.page import check_prefix
from ..feeds.fetch import new_client
from .brief_view import render as render_brief
from .security import COOKIE, Guard, Refused, Sessions, check_post
from .sources_edit import Conflict, Invalid, add, check_group, check_handle, remove
from .status import BRIEF_KINDS, TIMER, read_status

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")
ZONE = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+){0,2}")
MESSAGES = {
    "added": "Added.",
    "removed": "Removed.",
    "run": "A brief is being made: it takes a few minutes, reload to see it.",
    "fetching": "The feeds are being fetched and their briefs made: reload in a minute.",
    "busy": "A brief is being made right now: try again in a few minutes.",
    "refreshed": "Refreshed.",
}
READ_ONLY = ("This page shows the VPS's state and changes nothing there yet: change the lists or run a brief from "
             "the phone's page (open-settings-ui).")
FIRST_WAIT_SECONDS = 35  # the first open waits this long for the VPS's answer (ssh gives up after 30)


def _launch(argv: list[str], log: Path) -> None:
    """`argv` in a session of its own, so it outlives this page; its output in `log`, its environment the bare
    minimum (the scripts read .env themselves)."""
    env = {name: os.environ[name] for name in ("PATH", "HOME", "LANG", "TZ") if name in os.environ}
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("wb") as out:
        subprocess.Popen(argv, cwd=REPO, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         start_new_session=True, close_fds=True)


def _hhmm(at, tz) -> str:
    return at.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")


def clock_now(tz) -> str:
    """The time now on the page's clock (sources.yaml's `timezone:`, Paris by default), named: "18:20 Paris". No
    script on the page, so it is the time the page was made."""
    name = getattr(tz, "key", "") or str(tz)
    return f"{datetime.now(tz):%H:%M} {name.rpartition('/')[2].replace('_', ' ')}"


def until_next(next_run: str, since: str, tz, now: datetime | None = None) -> dict:
    """Time left until the next brief, as {"left": "2 h 40", "pct": 89}: `pct` is how far the wait from the latest
    brief (`since`) to the next one has gone. Both are "YYYY-MM-DD HH:MM" on `tz`; {} when `next_run` is not one
    (no timer, or a VPS's raw systemd text) or is past."""
    try:
        nxt = datetime.strptime(next_run, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except ValueError:
        return {}
    now = now or datetime.now(tz)
    seconds = (nxt - now).total_seconds()
    if seconds < 0:
        return {}
    hours, minutes = divmod(int(seconds // 60), 60)
    out = {"left": f"{hours} h {minutes:02d}" if hours else f"{minutes} min", "pct": None}
    try:
        start = datetime.strptime(since, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except ValueError:
        return out
    span = (nxt - start).total_seconds()
    if span > 0:
        out["pct"] = max(0, min(100, round(100 * (now - start).total_seconds() / span)))
    return out


def timer_zone(unit: Path = REPO / "deploy" / "vps" / TIMER) -> str:
    """The clock the timer's OnCalendar line names (the last word of `OnCalendar=*-*-* 18:00:00 Europe/Paris`)."""
    try:
        for line in unit.read_text(encoding="utf-8").splitlines():
            if line.startswith("OnCalendar="):
                words = line.split()
                return words[-1] if len(words) >= 3 and ZONE.fullmatch(words[-1]) else "UTC"
    except OSError:
        pass
    return "UTC"


def schedule_command(at: str, zone: str) -> str:
    """The root one-liner that moves the daily brief to `at` (HH:MM) on `zone`'s clock: the page cannot run it."""
    if not TIME.fullmatch(at) or not ZONE.fullmatch(zone):
        return ""
    unit = f"/etc/systemd/system/{TIMER}"
    return (f"sudo sed -i 's|^OnCalendar=.*|OnCalendar=*-*-* {at}:00 {zone}|' {unit}"
            f" && sudo systemctl daemon-reload && sudo systemctl restart {TIMER}")


def make_app(config: str | Path, sessions: Sessions, port: int, launch=_launch, discover_feed=None,
             remote=None) -> Guard:
    """`remote` (xmd/web/remote.py): show that server's state, asked on start and on Refresh, and change nothing."""
    config = Path(config)
    digests = read_digest_dir(config)
    tz = read_timezone(config)  # every time on the page is shown on this clock (Paris unless sources.yaml says)
    templates = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(default=True))
    css = (HERE / "templates" / "style.css").read_bytes()

    def find_feed(address: str, page: str = ""):
        with new_client() as client:
            return watch_page(address, page, client) if page else discover(address, client)

    discover_feed = discover_feed or find_feed

    def page(request: Request, session: str, *, error: str = "", status: int = 200) -> HTMLResponse:
        state = remote.snapshot if remote is not None else read_status(config)
        zone = timer_zone()
        at = request.query_params.get("at", "") if remote is None else ""
        html = templates.get_template("index.html").render(
            s=state, csrf=sessions.csrf[session], error=error, remote=remote,
            made_at=_hhmm(remote.made_at, tz) if remote and remote.made_at else "",
            clock=clock_now(tz),
            kinds=BRIEF_KINDS,
            until=until_next(state.next_run, state.latest_at, tz) if state else {},
            loaded_at=_hhmm(remote.loaded_at, tz) if remote and remote.loaded_at else "",
            message=MESSAGES.get(request.query_params.get("done", ""), ""),
            at=at if TIME.fullmatch(at) else "", schedule=schedule_command(at, zone) if at else "", zone=zone,
        )
        return HTMLResponse(html, status_code=status)

    def gate(request: Request) -> str | None:
        sessions.touch()
        return sessions.session(request.cookies.get(COOKIE))

    def message(text: str, status: int) -> HTMLResponse:
        return HTMLResponse(templates.get_template("message.html").render(text=text), status_code=status)

    async def index(request: Request):
        session = gate(request)
        if session is None:
            return message("Open the link the UI printed when it started (it works once). "
                           "If it was used or is older than 10 minutes, close the UI and open it again.", 401)
        if remote is not None:  # the first open waits for the VPS's first answer, off the event loop
            await run_in_threadpool(remote.ready.wait, FIRST_WAIT_SECONDS)
        return page(request, session)

    async def brief(request: Request):
        """The newest brief of a kind (X, feeds, YouTube; /brief is X's), to read: this machine's, or the VPS's as
        its last snapshot carried it."""
        if gate(request) is None:
            return message("Not logged in: open the link the UI printed when it started.", 401)
        kind = request.path_params.get("kind", "x")
        if kind not in BRIEF_KINDS:
            return message("no such brief", 404)
        state = remote.snapshot if remote is not None else read_status(config)
        newest = state.briefs.get(kind) if state is not None else None
        if newest is None or not newest.text:
            return message(f"No {BRIEF_KINDS[kind]} brief to read yet." if newest is None else
                           "The VPS sent no brief: update its code (docs/remote.md), then Refresh.", 404)
        html = templates.get_template("brief.html").render(
            name=newest.name, at=newest.at, size=newest.size, kind=BRIEF_KINDS[kind],
            body=Markup(await run_in_threadpool(render_brief, newest.text)))
        return HTMLResponse(html)

    async def login(request: Request):
        sessions.touch()
        session = sessions.login(request.query_params.get("token", ""))
        if session is None:
            return message("This link was used already, or is older than 10 minutes: close the UI and open it again.",
                           403)
        response = RedirectResponse("/", status_code=303)
        response.set_cookie(COOKIE, session, httponly=True, samesite="strict", path="/")
        return response

    async def style(_request: Request):
        return Response(css, media_type="text/css")

    async def act(request: Request):
        session = gate(request)
        if session is None:
            return message("Not logged in.", 401)
        try:
            form = check_post(request.headers, await request.body(), sessions, session)
        except ClientDisconnect:
            return message("too much", 413)
        except Refused as exc:
            return message(exc.reason, exc.status)
        action = request.path_params["action"]
        if action == "refresh":  # in local mode the page reads the disk on every view: nothing to ask
            worked = await run_in_threadpool(remote.refresh) if remote is not None else True
            return RedirectResponse("/?done=refreshed" if worked else "/", status_code=303)  # a failure: its banner
        if remote is not None:  # refused here, not only left off the page
            return message(READ_ONLY, 403)
        state = read_status(config)
        try:
            if action == "x-add":
                handle = check_handle(form.get("handle", ""))
                if handle.lower() in {line.key.lstrip("@").lower() for line in state.x_list.lines}:
                    raise Invalid(f"@{handle} is in the list already")
                add(state.x_list, handle, check_group(form.get("group", "")), form.get("sha", ""), digests)
                done = "added"
            elif action == "feed-add":
                group = check_group(form.get("group", ""))
                prefix = form.get("page", "").strip()
                try:
                    prefix = check_prefix(prefix) if prefix else ""
                except ValueError as exc:
                    raise Invalid(str(exc)) from None
                try:
                    found = discover_feed(form.get("address", "").strip(), prefix)
                except NoFeed as exc:
                    hint = (f" Its own links mostly start with {exc.prefixes[0][0]}: put that in \"posts' links start"
                            f" with\" to watch the page instead." if exc.prefixes else "")
                    raise NoFeed(f"{exc}.{hint}") from None
                if found.url in {f.url for f in state.feeds}:
                    raise Invalid("that feed is in the list already")
                line = found.url + (f" | page:{found.page}" if found.page else "")
                add(state.feed_list, line, group, form.get("sha", ""), digests)
                done = "added"
            elif action == "yt-add":
                typed = form.get("channel", "").strip()
                url = expand_channel(typed if typed.startswith(("@", "youtube:")) or "/" in typed else f"@{typed}")
                if url is None:
                    raise Invalid("not a YouTube channel: write its @name, as in https://www.youtube.com/@name")
                if url in {f.url for f in state.feeds + state.channels}:
                    raise Invalid("that channel is in the list already")
                line = f"@{url.rpartition('/@')[2]}" if "/@" in url else f"youtube:{url.rpartition('channel_id=')[2]}"
                add(state.yt_list, line, check_group(form.get("group", "")), form.get("sha", ""), digests)
                done = "added"
            elif action in ("x-remove", "feed-remove", "yt-remove"):
                listing = {"x-remove": state.x_list, "feed-remove": state.feed_list, "yt-remove": state.yt_list}[action]
                index = int(form.get("index", "-1")) if form.get("index", "").isdigit() else -1
                remove(listing, index, form.get("line", ""), form.get("sha", ""), digests)
                done = "removed"
            elif action == "run":
                window = form.get("window", "")
                if window not in ("24h", "since") or os.name == "nt":
                    raise Invalid("no such brief")
                if is_running(digests):
                    done = "busy"
                else:
                    launch(["bash", str(REPO / "deploy" / "brief.sh"), window], digests / ".ui-run.log")
                    done = "run"
            elif action == "fetch-feeds":
                if is_running(digests):
                    done = "busy"
                else:
                    launch([sys.executable, "-m", "xmd.cli", "--config", str(config.resolve()), "feeds", "brief"],
                           digests / ".ui-feeds.log")
                    done = "fetching"
            else:
                return message("no such action", 404)
        except Busy:
            done = "busy"
        except (Invalid, NoFeed) as exc:
            return page(request, session, error=str(exc), status=400)
        except Conflict as exc:
            return page(request, session, error=str(exc), status=409)
        return RedirectResponse(f"/?done={done}", status_code=303)

    app = Starlette(routes=[
        Route("/", index, methods=["GET"]),
        Route("/login", login, methods=["GET"]),
        Route("/brief", brief, methods=["GET"]),
        Route("/brief/{kind}", brief, methods=["GET"]),
        Route("/style.css", style, methods=["GET"]),
        Route("/do/{action}", act, methods=["POST"]),
    ])
    return Guard(app, port)
