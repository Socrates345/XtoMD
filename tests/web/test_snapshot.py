"""The VPS's state as one line of JSON: what the VPS sends is what the laptop shows, and anything else is refused."""

import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from xmd.core.models import FetchReport
from xmd.feeds.store import FeedStore
from xmd.web import snapshot
from xmd.web.snapshot import SnapshotError, from_json, to_json
from xmd.web.status import local_time, next_run_on, read_status

X_MD = "// mine\r\nalice | name:<b>Al</b>\r\n\r\n## finance | level:high\r\nfrank\r\n"
MADE = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)


def _no_systemd(*_a, **_k):
    raise OSError("no systemd here")


@pytest.fixture
def config(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "x.md").write_bytes(X_MD.encode())
    (tmp_path / "sources" / "rss.md").write_text("substack:example\nhttps://blog.example.org/feed.xml\n",
                                                 encoding="utf-8")
    (tmp_path / "digests").mkdir()
    (tmp_path / "digests" / "2026-12-15-6pm-24h-brief.md").write_text(
        "# Brief\n\n**12 posts · [3 sections](#s)**\n", encoding="utf-8")
    (tmp_path / ".env").write_text("XMD_TWITTERAPI_KEY=SECRET-VALUE-123\n", encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {(tmp_path / 'xmd.db').as_posix()}\ndigest_dir: {(tmp_path / 'digests').as_posix()}\n",
                      encoding="utf-8")
    return config


def _status(config):
    status = read_status(config, run=_no_systemd)
    status.x_fetched_at = "2026-12-15 17:58"
    status.x_report = FetchReport(MADE, 2, not_found=(("@gone", "no such account"),), failed=(("@x", "HTTP 500"),),
                                  warnings=("@alice: older tweets left out",))
    status.next_run = "Tue 2026-12-16 18:00:00 CET"
    return status


def test_what_the_vps_sends_is_what_the_laptop_shows(config):
    status = _status(config)
    back, made = from_json(to_json(status, MADE))
    assert made == MADE
    assert [line.key for line in back.x_list.lines] == ["alice", "frank"] and back.x_list.sha == status.x_list.sha
    assert back.x_list.newline == "\r\n" and back.x_list.groups == ["finance"]
    assert [(f.key, f.state, f.ok, f.line.index) for f in back.feeds] == [
        (f.key, f.state, f.ok, f.line.index) for f in status.feeds]
    assert back.x_report == status.x_report
    for name in ("x_fetched_at", "briefs", "next_run", "running", "keys"):
        assert getattr(back, name) == getattr(status, name)
    assert back.briefs["x"].size == "12 posts · 3 sections"


def test_keys_travel_as_set_or_not_never_as_values(config):
    text = to_json(_status(config), MADE)
    assert "SECRET-VALUE-123" not in text
    assert json.loads(text)["keys"]["XMD_TWITTERAPI_KEY"] is True
    assert text.isascii()


def test_each_feeds_last_fetch_travels_with_it(config, tmp_path):
    FeedStore(tmp_path / "feeds.db")  # makes the schema
    with sqlite3.connect(tmp_path / "feeds.db") as db:
        db.execute("INSERT INTO feeds (url, title, last_fetch_at, last_status, last_error, moved_to, listed_at) "
                   "VALUES (?, ?, ?, 'error', 'HTTP 403', 'https://new.example.org/feed', ?)",
                   ("https://blog.example.org/feed.xml", "<i>Blog</i>", "2026-12-15T17:59:00", "2026-12-15"))
    db.close()
    back, _ = from_json(to_json(_status(config), MADE))
    blog = next(f for f in back.feeds if f.url == "https://blog.example.org/feed.xml")
    assert (blog.title, blog.ok, blog.state, blog.moved_to) == (
        "<i>Blog</i>", False, "failed 2026-12-15 18:59: HTTP 403", "https://new.example.org/feed")
    assert next(f for f in back.feeds if f is not blog).state == "never fetched"


def _broken(config, change):
    raw = json.loads(to_json(_status(config), MADE))
    change(raw)
    return json.dumps(raw)


@pytest.mark.parametrize("change", [
    lambda r: r.update(version=2),
    lambda r: r.pop("made_at"),
    lambda r: r.update(made_at="yesterday"),
    lambda r: r.update(running="yes"),
    lambda r: r.update(next_run=["a"]),
    lambda r: r["briefs"]["x"].update(name="x" * 5000),
    lambda r: r["briefs"].update(other={"name": "", "at": "", "size": "", "text": ""}),
    lambda r: r.update(briefs=[]),
    lambda r: r["x_list"].update(text=None),
    lambda r: r["x_list"].update(newline="\r"),
    lambda r: r["x_list"].update(sha="not-hex!"),
    lambda r: r["feeds"][0].update(index=99),
    lambda r: r["feeds"][0].update(ok="fine"),
    lambda r: r.update(feeds={"a": 1}),
    lambda r: r["x_report"].update(failed=[["only one"]]),
    lambda r: r["x_report"].update(sources="2"),
    lambda r: r["x_report"].update(at="never"),
    lambda r: r.update(keys=[]),
])
def test_anything_but_a_snapshot_is_refused_whole(config, change):
    with pytest.raises(SnapshotError):
        from_json(_broken(config, change))


# ids: pytest copies a test's id into PYTEST_CURRENT_TEST, and Windows refuses a variable over 32767 characters
@pytest.mark.parametrize("text", ["", "not json", "[]", "null", "[" * 100_000],
                         ids=["empty", "not-json", "a-list", "null", "deep-nesting"])
def test_what_is_not_json_is_refused(text):
    with pytest.raises(SnapshotError):
        from_json(text)


def test_keys_the_page_does_not_know_are_dropped(config):
    back, _ = from_json(_broken(config, lambda r: r["keys"].update(SOMETHING_ELSE=True, XMD_LLM_API_KEY="v")))
    assert "SOMETHING_ELSE" not in back.keys and "XMD_LLM_API_KEY" not in back.keys


def test_the_vps_prints_it_as_one_line(config):
    done = subprocess.run([sys.executable, "-m", "xmd.web.snapshot", "--config", str(config)],
                          capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr
    assert done.stdout.count("\n") == 1
    back, _ = from_json(done.stdout)
    assert [line.key for line in back.x_list.lines] == ["alice", "frank"]


def test_the_vps_reads_and_writes_nothing(config, tmp_path):
    before = sorted(p.name for p in tmp_path.rglob("*"))
    assert snapshot.main(["--config", str(config)]) == 0
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_each_feed_is_shown_as_an_at_name_and_what_it_is(config, tmp_path):
    (tmp_path / "sources" / "rss.md").write_text(
        "## AI & science\nsubstack:yongzx\nhttps://www.vitalik.example/feed.xml\n"
        "youtube:UCabcdefghijklmnopqrstuv\n\n// a comment\n", encoding="utf-8")
    status = _status(config)
    shown = [(f.handle, f.kind) for f in status.feeds]
    assert shown == [("yongzx", "substack"), ("vitalik.example", "website"), ("UCabcdefghijklmnopqrstuv", "youtube")]
    back, _ = from_json(to_json(status, MADE))  # the same on the laptop, from the VPS's snapshot
    assert [(f.handle, f.kind) for f in back.feeds] == shown


def test_yt_md_travels_too_and_a_vps_from_before_it_still_reads(config, tmp_path):
    (tmp_path / "sources" / "yt.md").write_text("## ai\n@some_channel\n", encoding="utf-8")
    status = _status(config)
    assert [(f.handle, f.kind) for f in status.channels] == [("some_channel", "youtube")]
    back, _ = from_json(to_json(status, MADE))
    assert [(f.handle, f.line.group) for f in back.channels] == [("some_channel", "ai")]
    older = json.loads(to_json(status, MADE))
    del older["yt_list"], older["channels"]
    back, _ = from_json(json.dumps(older))
    assert back.channels == [] and back.yt_list.text == ""


def test_a_channel_in_any_script_shows_once_with_its_at_and_an_unreadable_line_says_so(config, tmp_path):
    (tmp_path / "sources" / "yt.md").write_text("@Вася\n@a b\n", encoding="utf-8")
    shown = [(f.handle, f.ok, f.state) for f in _status(config).channels]
    assert shown == [("Вася", None, "never fetched"), ("a b", False, "not read: not a YouTube channel")]


def test_only_the_key_of_the_backend_in_use_is_shown_and_sources_yaml_counts(config):
    text = config.read_text(encoding="utf-8")
    config.write_text(text + "x:\n  backend: tweetapi\n  tweetapi_api_key: SECRET-VALUE-456\n", encoding="utf-8")
    keys = read_status(config, run=_no_systemd).keys
    assert keys["XMD_TWEETAPI_KEY"] is True and "XMD_TWITTERAPI_KEY" not in keys
    assert "SECRET-VALUE-456" not in to_json(_status(config), MADE)


def test_the_newest_brief_of_each_kind_travels_whole_and_an_old_vps_sending_less_is_fine(config, tmp_path):
    (tmp_path / "digests" / "2026-12-15-6pm-rss-brief.md").write_text(
        "# RSS brief — 2026-12-15\n\n**2 new from 1 feed**\n", encoding="utf-8")
    status = _status(config)
    assert sorted(status.briefs) == ["rss", "x"] and "# Brief" in status.briefs["x"].text
    assert status.briefs["rss"].size == "2 new from 1 feed"
    back, _ = from_json(to_json(status, MADE))
    assert back.briefs == status.briefs
    raw = json.loads(to_json(status, MADE))
    assert raw["brief_name"] == "2026-12-15-6pm-24h-brief.md"  # what a laptop from before the feeds' briefs reads

    def old(r):  # a VPS from before the feeds' own briefs, and before the reading page
        r.pop("briefs")
        r.pop("brief_text")
    back, _ = from_json(_broken(config, old))
    assert list(back.briefs) == ["x"] and back.briefs["x"].text == "" and back.briefs["x"].name


def test_every_time_is_shown_on_the_configured_clock_paris_by_default():
    paris = ZoneInfo("Europe/Paris")
    assert local_time("2026-12-15T17:12:05+00:00", paris) == "2026-12-15 18:12"
    assert local_time("2026-12-15T17:12:05", paris) == "2026-12-15 18:12"  # no offset: UTC
    assert local_time("2026-07-15T17:12:05+00:00", paris) == "2026-07-15 19:12"  # summer time
    assert local_time("garbage", paris) == "garbage"
    assert local_time("2026-12-15T17:12:05+00:00", ZoneInfo("UTC")) == "2026-12-15 17:12"


def test_systemds_next_run_is_moved_to_the_configured_clock_or_left_as_it_says_it():
    paris = ZoneInfo("Europe/Paris")
    here = datetime(2026, 12, 16, 18, 0).astimezone()  # systemd speaks this machine's clock
    said = here.strftime("%a %Y-%m-%d %H:%M:%S ") + here.tzname()
    assert next_run_on(said, paris) == here.astimezone(paris).strftime("%Y-%m-%d %H:%M")
    assert next_run_on("n/a", paris) == "n/a"
    assert next_run_on("Tue 2026-12-16 18:00:00 XYZT", paris) == "Tue 2026-12-16 18:00:00 XYZT"


def test_a_vps_not_updated_yet_sends_its_rss_brief_under_the_old_name():
    from xmd.web.snapshot import _read_briefs

    sent = {"briefs": {"feeds": {"name": "2026-12-18-6pm-feeds-brief.md", "at": "", "size": "", "text": "# Feeds"}}}
    assert _read_briefs(sent)["rss"].text == "# Feeds"
