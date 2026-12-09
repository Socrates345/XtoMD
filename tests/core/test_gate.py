import re
import shlex
from pathlib import Path

import pytest

from xmd.core.gate import GATE_PATTERNS, blocked

VERIFY_SH = Path(__file__).resolve().parents[2] / "deploy" / "termux" / "verify.sh"


def test_the_patterns_are_the_gates_own():
    line = re.search(r"^PATTERNS=\((.*)\)$", VERIFY_SH.read_text(encoding="utf-8"), re.M)
    assert line, "verify.sh no longer has its PATTERNS=(...) line"
    assert tuple(shlex.split(line.group(1))) == GATE_PATTERNS


@pytest.mark.parametrize("text, found", [
    ("Why JavaScript: the good parts", "javascript:"),
    ("Prices $=100", "$="),
    ("<SCRIPT>alert(1)</SCRIPT>", "<script"),
    ("open obsidian://vault", "obsidian://"),
    ("A plain headline about rates", None),
    ("Java script and dollars $ = fine", None),
])
def test_blocked_finds_any_pattern_whatever_the_case(text, found):
    assert blocked(text) == found
