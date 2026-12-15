"""Whether keys are set, never what they are.

The web UI shows a line per key ("set" / "not set") and nothing more: it never reads a value into anything that
outlives this function, never writes one, never prints one (decision 8 of docs/plans/2026-12-09-rss-and-ui.md).
"""

from __future__ import annotations

import os
from pathlib import Path


def keys_set(env_file: Path, names: tuple[str, ...]) -> dict[str, bool]:
    """{name: whether it has a non-empty value}, from the environment or a `.env` file (`NAME=value` lines, `export`
    and quotes allowed, `#` comments). Each value is looked at for being empty and dropped on the spot."""
    found = {name: bool(os.environ.get(name, "").strip()) for name in names}
    try:
        lines = Path(env_file).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return found
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        name = name.strip()
        if name in found and not found[name]:
            found[name] = bool(value.strip().strip("'\"").strip())
    return found

