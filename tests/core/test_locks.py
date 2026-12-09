import sys

import pytest

if sys.platform == "win32":
    pytest.skip("flock is POSIX", allow_module_level=True)

import fcntl  # noqa: E402

from xmd.core.locks import LOCK_NAME, Busy, brief_lock, is_running  # noqa: E402


def test_the_lock_is_the_one_brief_sh_takes(tmp_path):
    assert not is_running(tmp_path)
    assert not (tmp_path / LOCK_NAME).exists()  # asking makes nothing
    with open(tmp_path / LOCK_NAME, "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)  # brief.sh's flock(1), say
        assert is_running(tmp_path)
        with pytest.raises(Busy):
            with brief_lock(tmp_path, wait=0.3):
                pass
    with brief_lock(tmp_path):
        assert is_running(tmp_path)
    assert not is_running(tmp_path)
