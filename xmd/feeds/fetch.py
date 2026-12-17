"""Fetching feeds politely and safely.

Polite (what feed publishers ask of readers): a conditional GET, so a feed that has not changed costs a `304` and no
body; an honest User-Agent naming the tool (no browser disguise, no URL, nothing about you); one request at a time per
site, four sites at most at once; `Retry-After` honoured on 429 and 503, and a feed that keeps failing asked less
and less often (backoff in store.py).

Safe: every request and every redirect hop goes through net.py (public addresses only, pinned); the body is capped
at MAX_BYTES as it arrives, counted after decompression so a small gzip bomb can't inflate past it; and every error
is said in words of our own, never the server's.
"""

from __future__ import annotations

import ssl
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import TypeVar
from urllib.parse import urljoin, urlsplit

import httpx

from .. import __version__
from ..core.urls import web_link
from .net import Blocked, Resolver, pinned_request, resolve

USER_AGENT = f"XtoMD-feeds/{__version__}"
ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.9, */*;q=0.5"
MAX_BYTES = 5 * 1024 * 1024  # a Substack feed, the heaviest kind (full posts inside), is about 1 MB
MAX_REDIRECTS = 5
REDIRECTS = (301, 302, 303, 307, 308)
TIMEOUT = httpx.Timeout(20.0, connect=10.0)  # 20 s between two reads; 10 s to connect
MAX_SECONDS_PER_FEED = 45.0  # a server that drips bytes slower than the read timeout is cut off here
WORKERS = 4  # sites fetched at once
RUN_SECONDS = 120.0  # the whole fetch: a feed not reached by then waits for the next one, and the brief goes on


@dataclass
class Fetched:
    url: str  # as listed
    status: str  # "ok" | "not-modified" | "error" | "not-reached" (the run ended first: no fault of the feed's)
    code: int | None = None  # the last HTTP status, if any
    body: bytes = b""
    content_type: str = ""
    etag: str = ""
    last_modified: str = ""
    final_url: str = ""  # where the body came from, after redirects: relative links in it resolve against this
    moved_to: str = ""  # set when every redirect on the way was permanent (301/308): the feed's new address
    error: str = ""  # our own words: "HTTP 404", "timed out", "blocked address", ...
    retry_after: float | None = None  # seconds the server asked us to wait (429/503)


def _retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _error_words(exc: BaseException) -> str:
    if isinstance(exc, Blocked):
        return "blocked address"
    if isinstance(exc, httpx.TimeoutException):
        return "timed out"
    if isinstance(exc, ssl.SSLError) or "certificate" in str(exc).lower() or "ssl" in type(exc).__name__.lower():
        return "TLS error"
    if isinstance(exc, httpx.ConnectError):
        return "could not connect"
    if isinstance(exc, httpx.TransportError):
        return "connection error"
    return "fetch failed"


def fetch_one(client: httpx.Client, url: str, etag: str = "", last_modified: str = "",
              resolver: Resolver = resolve) -> Fetched:
    """GET one feed, following up to MAX_REDIRECTS redirects by hand (each hop checked by net.py)."""
    result = Fetched(url=url, status="error")
    headers = {"User-Agent": USER_AGENT, "Accept": ACCEPT}
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    current = url
    all_permanent = True
    started = time.monotonic()
    try:
        for hop in range(MAX_REDIRECTS + 1):
            request = pinned_request(client, httpx.URL(current), headers, resolver)
            response = client.send(request, stream=True)
            try:
                result.code = response.status_code
                stream = response.extensions.get("network_stream")
                peer = stream.get_extra_info("server_addr") if stream is not None else None
                if peer and str(peer[0]) != request.url.host:  # connected somewhere else than the checked address
                    raise Blocked(request.url.host)
                if response.status_code in REDIRECTS:  # by code: httpx's is_redirect also says yes to a 304
                    target = web_link(urljoin(current, response.headers.get("location", "")))
                    if target is None or hop == MAX_REDIRECTS:
                        result.error = "bad redirect" if target is None else "too many redirects"
                        return result
                    all_permanent = all_permanent and response.status_code in (301, 308)
                    current = target
                    continue
                result.final_url = current
                if all_permanent and current != url:
                    result.moved_to = current
                if response.status_code == 304:
                    result.status = "not-modified"
                    result.etag, result.last_modified = etag, last_modified
                    return result
                if response.status_code in (429, 503):
                    result.retry_after = _retry_after(response.headers.get("retry-after"))
                if response.status_code != 200:
                    result.error = "blocked (HTTP 403)" if response.status_code == 403 else f"HTTP {response.status_code}"
                    return result
                body = bytearray()
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        result.error = "too large"
                        return result
                    if time.monotonic() - started > MAX_SECONDS_PER_FEED:
                        result.error = "timed out"
                        return result
                result.status = "ok"
                result.body = bytes(body)
                result.content_type = response.headers.get("content-type", "")
                result.etag = response.headers.get("etag", "")
                result.last_modified = response.headers.get("last-modified", "")
                return result
            finally:
                response.close()
    except httpx.InvalidURL:  # a Location httpx itself can't read
        result.error = "bad redirect"
    except (Blocked, httpx.HTTPError, ssl.SSLError, OSError) as exc:
        result.error = _error_words(exc)
    return result


def new_client(transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """The one client feeds use: no proxy from the environment (trust_env=False), no automatic redirects (net.py
    checks each hop), TLS verified (against the name, see net.pinned_request)."""
    return httpx.Client(timeout=TIMEOUT, follow_redirects=False, trust_env=False, transport=transport)


T = TypeVar("T")


def fetch_many(wanted: list[tuple[str, str, str]], client: httpx.Client | None = None,
               resolver: Resolver = resolve, run_seconds: float = RUN_SECONDS,
               then: Callable[[Fetched], T] | None = None) -> dict[str, Fetched | T]:
    """{url: Fetched} for each (url, etag, last_modified) in `wanted`: one site at a time each, WORKERS sites at
    once, all of it within `run_seconds`. What is not done by then is "not-reached", or timed out if its site had
    already kept us waiting longer than the read timeout.

    `then`, if given, is applied to each Fetched in the thread that fetched it, and its result is kept instead: the
    caller reads a body there and lets it go, so a run holds WORKERS bodies at most, not one per feed (a YouTube
    channel's page is about a megabyte, and a small server has a few hundred to spare)."""
    then = then or (lambda fetched: fetched)
    deadline = time.monotonic() + run_seconds
    by_site: dict[str, list[tuple[str, str, str]]] = {}
    for item in wanted:
        by_site.setdefault((urlsplit(item[0]).hostname or "").lower(), []).append(item)
    results: dict[str, Fetched | T] = {}
    started: dict[str, float] = {}
    own = client is None
    client = client or new_client()

    def one_site(items: list[tuple[str, str, str]]) -> None:
        for url, etag, last_modified in items:
            if time.monotonic() >= deadline:  # the caller has moved on: what is left is not reached
                return
            started[url] = time.monotonic()
            results[url] = then(fetch_one(client, url, etag, last_modified, resolver))

    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        futures = [pool.submit(one_site, items) for items in by_site.values()]
        wait(futures, timeout=run_seconds)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if own:
            client.close()
    # a snapshot: a fetch still running past the deadline must not change what the caller was given
    done = dict(results)
    ended = time.monotonic()

    def unfinished(url: str) -> Fetched:
        if url in started and ended - started[url] > TIMEOUT.read:
            return Fetched(url=url, status="error", error="timed out")
        return Fetched(url=url, status="not-reached")

    return {url: done[url] if url in done else then(unfinished(url)) for url, _, _ in wanted}
