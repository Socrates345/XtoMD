import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "extras"))  # the extras are run from a checkout, not installed

import freeze_export  # noqa: E402

BROKEN = 'x:\n  backend: [twitterapi\n  api_key: "sekret-value"\n'  # a syntax error with the key on the next line


def test_freeze_export_reports_a_broken_config_in_one_line(tmp_path):
    path = tmp_path / "sources.yaml"
    path.write_text(BROKEN, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        freeze_export.main(["--from", "2026-09-18T16:00", "--to", "2026-09-19T16:00", "--config", str(path)])
    message = str(stopped.value)
    assert message.startswith("config error:") and "not valid YAML" in message and "sekret-value" not in message
