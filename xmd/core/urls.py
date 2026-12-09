"""Links from anyone's text (a feed, a page): which ones are kept, how two spellings of one are found equal, and
how one is written as the target of a markdown link."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

MAX_URL = 2000  # longer is not a link anyone shares: a tracker, or an attempt to bloat the page
# query fields that only say where a click came from: two links that differ by them are the same page
_TRACKING = ("utm_", "fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src")
_TRACKING_EXACT = frozenset(t for t in _TRACKING if not t.endswith("_"))
_TRACKING_PREFIX = tuple(t for t in _TRACKING if t.endswith("_"))
_DEFAULT_PORTS = {"http": 80, "https": 443}


def web_link(url: str) -> str | None:
    """`url` stripped, if it is one worth writing down: http or https, with a host, no space or control character,
    at most MAX_URL characters. Anything else (`javascript:`, `file:`, a relative path, a data URL) is None."""
    url = (url or "").strip()
    if not url or len(url) > MAX_URL or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        return None
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018  (raises on a port that is no number)
    except ValueError:
        return None
    if parts.scheme.lower() not in _DEFAULT_PORTS or not parts.hostname:
        return None
    return url


def canonical(url: str) -> str:
    """The form two spellings of one link share: scheme and host lowercased, no user name or password, no default
    port, no #fragment, no tracking fields in the query (utm_*, fbclid, ...), no trailing `/` (but the root's).
    Only for comparing: the link written down stays the one the feed gave."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if parts.port and parts.port != _DEFAULT_PORTS.get(scheme):
        host = f"{host}:{parts.port}"
    path = parts.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
                       if k.lower() not in _TRACKING_EXACT and not k.lower().startswith(_TRACKING_PREFIX)])
    return urlunsplit((scheme, host, path, query, ""))


def md_target(url: str) -> str:
    """`url` safe as the target of a markdown link `[..](url)`: what could end it or start markup inside it is
    percent-encoded. `url` must already have passed web_link (no spaces)."""
    for char, code in (("\\", "%5C"), ("(", "%28"), (")", "%29"), ("[", "%5B"), ("]", "%5D"),
                       ("<", "%3C"), (">", "%3E"), ('"', "%22"), ("`", "%60")):
        url = url.replace(char, code)
    return url
