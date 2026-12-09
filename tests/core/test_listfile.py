import os

from xmd.core import listfile
from xmd.core.listfile import KEEP_BACKUPS, add_line, read_text, write_text

LIST = "// mine\nalice\n\n## finance | level:high\nfrank\n\n## chat\ndave\n"


def test_a_line_goes_at_the_end_of_its_section_and_nothing_else_moves():
    assert add_line(LIST, "erin", "finance") == "// mine\nalice\n\n## finance | level:high\nfrank\nerin\n\n## chat\ndave\n"
    assert add_line(LIST, "bob") == "// mine\nalice\nbob\n\n## finance | level:high\nfrank\n\n## chat\ndave\n"
    assert add_line(LIST, "zed", "New") == LIST + "\n## new\nzed\n"
    assert add_line("", "zed", "new") == "## new\nzed\n"
    assert add_line("", "zed") == "zed\n"


def test_writing_keeps_line_ends_bom_and_mode_and_backs_up_the_old_text(tmp_path):
    path = tmp_path / "x.md"
    path.write_bytes("﻿alice\r\nbob\r\n".encode())
    os.chmod(path, 0o600)
    text, newline, bom = read_text(path)
    assert (text, newline, bom) == ("alice\nbob\n", "\r\n", True)
    write_text(path, text + "carol\n", newline, bom)
    assert path.read_bytes() == "﻿alice\r\nbob\r\ncarol\r\n".encode()
    assert path.stat().st_mode & 0o777 == 0o600
    backups = list((tmp_path / ".backup").iterdir())
    assert len(backups) == 1 and backups[0].read_bytes() == "﻿alice\r\nbob\r\n".encode()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".x.md")] == []  # no temporary file left


def test_only_the_newest_backups_are_kept(tmp_path):
    path = tmp_path / "rss.md"
    path.write_text("a\n", encoding="utf-8")
    for k in range(KEEP_BACKUPS + 5):
        listfile.write_text(path, f"{k}\n")
    assert len(list((tmp_path / ".backup").iterdir())) == KEEP_BACKUPS
