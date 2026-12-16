"""What stands between the page and anything else that can reach 127.0.0.1.

- **Login.** The server prints a one-time link with a 256-bit token, valid 10 minutes and once. Opening it trades
  the token for a session cookie (HttpOnly, SameSite=Strict), kept in memory only: a restart logs everyone out.
- **Host.** The Host header must be exactly 127.0.0.1:PORT or localhost:PORT, so a page elsewhere cannot reach
  this one through a name that resolves to 127.0.0.1 (DNS rebinding).
- **POST.** The Origin (else the Referer) must be this page's own, Sec-Fetch-Site (when sent) same-origin, the body
  a plain form of at most 64 KB, and its `csrf` field the session's token.
- **Headers.** A CSP that allows no script at all and nothing from elsewhere, no framing, no referrer to
  other sites (same-origin: `no-referrer` makes browsers send `Origin: null` on the page's own forms), no cache.
"""

from __future__ import annotations

import hmac
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs

TOKEN_SECONDS = 600
MAX_BODY = 64 * 1024
MAX_FIELDS = 20
COOKIE = "xmd_ui"
CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; "
       "base-uri 'none'")
HEADERS = [
    (b"content-security-policy", CSP.encode()),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"same-origin"),  # no-referrer would make browsers send `Origin: null`
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
]


class Refused(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass
class Sessions:
    """The login token and the sessions it opened, and when the page was last used (for the idle stop)."""

    clock: object = time.monotonic
    token: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    born: float = 0.0
    used: bool = False
    csrf: dict[str, str] = field(default_factory=dict)  # session id -> its CSRF token
    last_seen: float = 0.0

    def __post_init__(self):
        self.born = self.last_seen = self.clock()

    def touch(self) -> None:
        self.last_seen = self.clock()

    def login(self, token: str) -> str | None:
        """A new session id for the right token, once, within TOKEN_SECONDS; None otherwise."""
        fresh = not self.used and self.clock() - self.born <= TOKEN_SECONDS
        if not (fresh and hmac.compare_digest(token.encode(), self.token.encode())):
            return None
        self.used = True
        session = secrets.token_urlsafe(32)
        self.csrf[session] = secrets.token_urlsafe(32)
        return session

    def session(self, cookie: str | None) -> str | None:
        """The session id the cookie names, if it is one of ours."""
        if not cookie:
            return None
        return next((s for s in self.csrf if hmac.compare_digest(s.encode(), cookie.encode())), None)


def allowed_hosts(port: int) -> frozenset[str]:
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})


def check_post(headers, body: bytes, sessions: Sessions, session: str) -> dict[str, str]:
    """The form's fields, once the request has shown it comes from this page; Refused otherwise."""
    expected = f"http://{headers.get('host', '')}"
    origin, referer = headers.get("origin"), headers.get("referer")
    if origin is not None:
        if origin != expected:
            raise Refused(403, "this form was not sent from this page")
    elif not (referer and referer.startswith(expected + "/")):
        raise Refused(403, "this form was not sent from this page")
    if headers.get("sec-fetch-site", "same-origin") != "same-origin":
        raise Refused(403, "this form was not sent from this page")
    if headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        raise Refused(415, "not a form")
    if len(body) > MAX_BODY:
        raise Refused(413, "too much")
    try:
        fields = parse_qs(body.decode("utf-8"), keep_blank_values=True, strict_parsing=False,
                          max_num_fields=MAX_FIELDS)
    except (UnicodeDecodeError, ValueError):
        raise Refused(400, "not a form") from None
    form = {name: values[0] for name, values in fields.items()}
    if not hmac.compare_digest(form.get("csrf", "").encode(), sessions.csrf[session].encode()):
        raise Refused(403, "this page is too old: reload it")
    return form


class Guard:
    """ASGI middleware: the Host check, the body cap and the headers, for every request and response."""

    def __init__(self, app, port: int):
        self.app = app
        self.hosts = allowed_hosts(port)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        if headers.get("host") not in self.hosts:
            return await _plain(send, 421, "wrong host")
        try:
            if int(headers.get("content-length") or 0) > MAX_BODY:
                return await _plain(send, 413, "too much")
        except ValueError:
            return await _plain(send, 400, "bad request")
        received = 0

        async def capped_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_BODY:
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message):
            if message["type"] == "http.response.start":
                kept = [(k, v) for k, v in message.get("headers", []) if k.lower() not in dict(HEADERS)]
                message = {**message, "headers": kept + HEADERS}
            await send(message)

        await self.app(scope, capped_receive, guarded_send)


async def _plain(send, status: int, text: str) -> None:
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"text/plain; charset=utf-8"), *HEADERS]})
    await send({"type": "http.response.body", "body": text.encode()})
