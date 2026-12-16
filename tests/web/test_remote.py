"""The laptop asking the VPS: one ssh call per refresh, a failure that keeps the last answer and says why."""

import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from xmd.web.remote import MAX_BYTES, Remote, check_host
from xmd.web.snapshot import to_json
from xmd.web.sources_edit import Listing
from xmd.web.status import Status

MADE = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


def _snapshot(next_run="Tue 2026-12-16 18:00:00 CET") -> bytes:
    status = Status(x_list=Listing(Path("x.md"), "alice\nbob\n", "\n", False, "ab" * 32),
                    feed_list=Listing(Path("rss.md"), "", "\n", False, ""), next_run=next_run)
    return (to_json(status, MADE) + "\n").encode()


class Ssh:
    """subprocess.run as ssh would answer, one answer per call."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        return subprocess.CompletedProcess(argv, code, out, err)


def test_a_refresh_is_one_ssh_call_that_cannot_prompt_or_hang():
    ssh = Ssh((0, _snapshot(), b""))
    remote = Remote("xmd-vps-status", run=ssh)
    assert remote.refresh() and remote.error == "" and remote.ready.is_set()
    argv, kwargs = ssh.calls[0]
    assert argv[0] == "ssh" and argv[-1] == "xmd-vps-status" and "BatchMode=yes" in argv
    assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["timeout"] == 30
    assert [line.key for line in remote.snapshot.x_list.lines] == ["alice", "bob"]
    assert remote.made_at == MADE and remote.loaded_at is not None


@pytest.mark.parametrize("answer, said", [
    ((255, b"", b"xmd@vps: Permission denied (publickey).\r\n"), "could not reach the VPS as xmd-vps-status: "
                                                                  "xmd@vps: Permission denied (publickey)."),
    ((2, b"", b"this key reads the VPS's state ... nothing else\n"), "the VPS could not read its state (exit 2)"),
    ((0, b"garbage", b""), "unreadable"),
    ((0, b"x" * (MAX_BYTES + 1), b""), "more than a snapshot"),
    (subprocess.TimeoutExpired("ssh", 30), "did not answer within 30 seconds"),
    (FileNotFoundError("ssh"), "ssh is not installed"),
])
def test_a_failed_refresh_keeps_the_last_answer_and_says_why(answer, said):
    remote = Remote("xmd-vps-status", run=Ssh((0, _snapshot("first"), b""), answer))
    assert remote.refresh()
    first = remote.snapshot
    assert not remote.refresh()
    assert said in remote.error
    assert remote.snapshot is first and remote.snapshot.next_run == "first"


def test_a_first_refresh_that_fails_leaves_nothing_to_show():
    remote = Remote("xmd-vps-status", run=Ssh((255, b"", b"ssh: Could not resolve hostname\n")))
    assert not remote.refresh()
    assert remote.snapshot is None and remote.ready.is_set() and "Could not resolve" in remote.error


def test_the_next_refresh_that_works_clears_the_error():
    remote = Remote("h", run=Ssh((255, b"", b""), (0, _snapshot(), b"")))
    remote.refresh()
    assert remote.refresh() and remote.error == ""


def test_two_refreshes_at_once_ask_once():
    gate, asked = threading.Event(), []

    def slow(argv, **kwargs):
        asked.append(argv)
        gate.wait(5)
        return subprocess.CompletedProcess(argv, 0, _snapshot(), b"")

    remote = Remote("h", run=slow)
    first = threading.Thread(target=remote.refresh)
    first.start()
    while not asked:
        pass
    second = threading.Thread(target=remote.refresh)
    second.start()
    gate.set()
    first.join(5)
    second.join(5)
    assert len(asked) == 1 and remote.snapshot is not None


@pytest.mark.parametrize("host", ["", "-oProxyCommand=sh", "a b", "user@host", "host;ls", "x" * 101, "../x"])
def test_only_a_host_alias_is_taken(host):
    with pytest.raises(ValueError):
        check_host(host)


@pytest.mark.parametrize("host", ["xmd-vps-status", "vps.example.org", "my_vps2"])
def test_a_host_alias_is_taken(host):
    assert check_host(host) == host
