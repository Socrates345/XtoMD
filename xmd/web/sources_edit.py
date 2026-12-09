"""Adding and removing one line of sources/x.md or sources/rss.md, and nothing else.

Every other byte of the list stays as it was: comments, order, blank lines, a BOM, CRLF line ends. An edit names
the file's hash and, for a removal, the exact line it saw: if either changed since the page was made, the edit is
refused (Conflict) rather than applied to a list the reader has not seen. The result is parsed again before it is
written, and refused unless it holds exactly one entry more, or one fewer. The write is a backup, then a temporary
file and a rename (xmd/core/listfile.py), under the brief's lock, never while a brief is being made.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from ..core import listfile
from ..core.locks import brief_lock
from ..feeds.config import uncomment

HANDLE = re.compile(r"@?([A-Za-z0-9_]{1,15})")
GROUP = re.compile(r"[\w][\w .&'-]{0,39}")


class Conflict(Exception):
    """The list is not what the page showed: nothing was written."""


class Invalid(ValueError):
    """What was typed is not something the list can hold: nothing was written."""


@dataclass(frozen=True)
class Line:
    index: int  # in the file's lines, from 0
    key: str  # the first field: a handle, a feed address or shortcut
    options: str  # the rest of the line's fields, as written ("" when none)
    group: str  # its `## group`, "" before the first one
    text: str  # the whole line, as written


@dataclass(frozen=True)
class Listing:
    path: Path
    text: str  # "\n" line ends, no BOM
    newline: str
    bom: bool
    sha: str  # of the file's bytes as they are on disk ("" when there is no file)

    @property
    def lines(self) -> list[Line]:
        return entries(self.text)

    @property
    def groups(self) -> list[str]:
        return list(dict.fromkeys(line.group for line in self.lines if line.group))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


def read_listing(path: Path) -> Listing:
    text, newline, bom = listfile.read_text(path)
    return Listing(path, text, newline, bom, _sha(path))


def entries(text: str) -> list[Line]:
    """The entries of a list, in order: every line that is not blank, a comment or a `## group` header."""
    found, group = [], ""
    for index, raw in enumerate(text.split("\n")):
        stripped = raw.strip()
        if stripped.startswith("##"):
            group = uncomment(stripped.lstrip("#")).partition("|")[0].strip().lower()
            continue
        line = uncomment(raw).strip()
        if not line:
            continue
        key, _, options = line.partition("|")
        found.append(Line(index, key.strip(), options.strip(), group, raw))
    return found


def check_group(group: str) -> str:
    group = " ".join(group.split()).lower()
    if group and not GROUP.fullmatch(group):
        raise Invalid("a group is a name of up to 40 letters, digits, spaces and . & ' -")
    return group


def check_handle(handle: str) -> str:
    match = HANDLE.fullmatch(handle.strip())
    if not match:
        raise Invalid("an X handle is 1 to 15 letters, digits or _ (with or without its @)")
    return match.group(1)


def _write(listing: Listing, text: str, expected: int, digests: Path) -> None:
    if len(entries(text)) != expected:  # the edit did something else than it says: never written
        raise Conflict("the list would not read back as expected: nothing was written")
    with brief_lock(digests):  # no wait: a brief being made reads these lists (Busy says try again)
        if _sha(listing.path) != listing.sha:
            raise Conflict(f"{listing.path.name} changed since this page was loaded: reload it")
        listing.path.parent.mkdir(parents=True, exist_ok=True)
        listfile.write_text(listing.path, text, listing.newline, listing.bom)


def add(listing: Listing, line: str, group: str, seen_sha: str, digests: Path) -> None:
    """`line` added at the end of its group (a new `## group` at the end when there is none)."""
    if seen_sha != listing.sha:
        raise Conflict(f"{listing.path.name} changed since this page was loaded: reload it")
    _write(listing, listfile.add_line(listing.text, line, group), len(listing.lines) + 1, digests)


def remove(listing: Listing, index: int, seen_text: str, seen_sha: str, digests: Path) -> None:
    """The entry on line `index`, if that line is still `seen_text`; every other line stays."""
    if seen_sha != listing.sha:
        raise Conflict(f"{listing.path.name} changed since this page was loaded: reload it")
    if not any(line.index == index and line.text == seen_text for line in listing.lines):
        raise Conflict("that entry is no longer on that line: reload the page")
    lines = listing.text.split("\n")
    del lines[index]
    _write(listing, "\n".join(lines), len(listing.lines) - 1, digests)
