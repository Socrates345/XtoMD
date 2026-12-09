"""OPML (the subscriptions file every feed reader exports: Feedly, Inoreader, NetNewsWire...) into rss.md lines.

Read with defusedxml, DTDs and entities refused: an OPML file comes from somewhere else, and XML can carry a bomb.
A folder becomes a `## group`; a feed's title becomes its `name:`.
"""

from __future__ import annotations

from defusedxml import ElementTree

from ..core.urls import web_link

_UNSAFE_NAME = str.maketrans({"|": " ", "/": " ", "#": " ", '"': "'", "\n": " ", "\r": " "})


def _name(text: str) -> str:
    """A title safe as a `name:` value: no separator, comment mark or quote, one line, at most 80 characters."""
    return " ".join((text or "").translate(_UNSAFE_NAME).split())[:80]


def opml_lines(data: bytes, already: set[str] = frozenset()) -> list[str]:
    """rss.md lines for the feeds in an OPML file, grouped by its folders; the feeds in `already` left out."""
    root = ElementTree.fromstring(data, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    body = root.find("body")
    if body is None:
        raise ValueError("not an OPML file (no <body>)")
    groups: dict[str, list[str]] = {}
    seen = set(already)

    def walk(node, group: str) -> None:
        for outline in node.findall("outline"):
            url = web_link(outline.get("xmlUrl", ""))
            title = _name(outline.get("title") or outline.get("text") or "")
            if url:
                if url not in seen:
                    seen.add(url)
                    groups.setdefault(group, []).append(f"{url} | name:{title}" if title else url)
            else:
                walk(outline, title.lower() or group)

    walk(body, "")
    lines: list[str] = []
    for group, feeds in groups.items():
        if group:
            lines += ["", f"## {group}"]
        lines += feeds
    return lines
