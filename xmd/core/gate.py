"""The vault gate's forbidden patterns, mirrored from deploy/termux/verify.sh (and promote.ps1 on the laptop).

A file holding any of these, anywhere and in any case, is quarantined instead of reaching the vault. What the tool
writes from anyone's text (a feed's title, a link) is checked against them first, so one odd headline can't get a
whole brief quarantined. The fix is always to leave that text out, never to disguise it: the gate stays the judge.
tests/core/test_gate.py checks this list against verify.sh's own.
"""

from __future__ import annotations

GATE_PATTERNS: tuple[str, ...] = ("<%", "dataviewjs", "$=", "<script", "<iframe", "<object", "<embed",
                                  "javascript:", "obsidian://", "file:///")


def blocked(text: str) -> str | None:
    """The first gate pattern `text` holds (case-insensitive, as the gate's `grep -F -i`), or None."""
    low = text.lower()
    return next((p for p in GATE_PATTERNS if p in low), None)
