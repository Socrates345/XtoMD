"""Writing a list you edit by hand (sources/x.md, sources/rss.md) without ever losing it.

Every change: a copy of the file as it was goes to `<folder>/.backup/<name>.<UTC stamp>` (the newest KEEP_BACKUPS kept),
then the new text is written to a temporary file in the same folder, flushed to disk, and renamed over the old one in
one step, so a crash leaves either the old file or the new one, never half of each. Line endings and a BOM the file
had are kept.
"""

from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

KEEP_BACKUPS = 30
BACKUP_DIR = ".backup"


def read_text(path: Path) -> tuple[str, str, bool]:
    """(text with "\\n" line ends, the line end the file uses, whether it starts with a BOM). Missing: empty."""
    path = Path(path)
    if not path.exists():
        return "", "\n", False
    raw = path.read_bytes().decode("utf-8")
    bom = raw.startswith("﻿")
    raw = raw.removeprefix("﻿")
    newline = "\r\n" if "\r\n" in raw else "\n"
    return raw.replace("\r\n", "\n"), newline, bom


def backup(path: Path) -> Path | None:
    """Copy `path` into its folder's .backup/ (nothing if it doesn't exist); keep the newest KEEP_BACKUPS."""
    path = Path(path)
    if not path.exists():
        return None
    folder = path.parent / BACKUP_DIR
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    copy = folder / f"{path.name}.{stamp}"
    copy.write_bytes(path.read_bytes())
    old = sorted(folder.glob(f"{path.name}.*"))
    for stale in old[:-KEEP_BACKUPS]:
        stale.unlink()
    return copy


def write_text(path: Path, text: str, newline: str = "\n", bom: bool = False) -> None:
    """Back up, then replace `path` with `text` atomically (see the module's docstring)."""
    path = Path(path)
    backup(path)
    data = ("﻿" if bom else "") + text.replace("\n", newline)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if path.exists():
            os.chmod(temp, path.stat().st_mode & 0o777)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _is_header(line: str) -> bool:
    return line.strip().startswith("##")


def _header_name(line: str) -> str:
    return line.strip().lstrip("#").split("|")[0].split("//")[0].strip().lower()


def add_line(text: str, line: str, group: str = "") -> str:
    """`text` (a list) with `line` added at the end of its `## group` section (the lines before the first header
    for no group), or under a new `## group` header at the end. Every other line stays exactly as it was."""
    lines = text.split("\n") if text else []
    group = group.strip().lower()
    if group:
        start = next((k for k, l in enumerate(lines) if _is_header(l) and _header_name(l) == group), None)
        if start is None:
            while lines and not lines[-1].strip():
                lines.pop()
            return "\n".join(lines + ([""] if lines else []) + [f"## {group}", line]) + "\n"
        end = next((k for k in range(start + 1, len(lines)) if _is_header(lines[k])), len(lines))
    else:
        start, end = -1, next((k for k, l in enumerate(lines) if _is_header(l)), len(lines))
    at = end
    while at - 1 > start and not lines[at - 1].strip():  # after the section's last written line, not its blanks
        at -= 1
    lines.insert(at, line)
    out = "\n".join(lines)
    return out if out.endswith("\n") else out + "\n"
