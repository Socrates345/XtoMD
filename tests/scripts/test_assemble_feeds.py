"""The feeds in a real assemble: the block on top, the fragment beside the brief, and the marking after it."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))  # the scripts are run from a checkout
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_ad_check, next to this file

import assemble_brief  # noqa: E402
from test_ad_check import _run  # noqa: E402  (the same small world: three tweets, a fake model)

from xmd.core.gate import blocked  # noqa: E402
from xmd.feeds.config import Feed  # noqa: E402
from xmd.feeds.fetch import Fetched  # noqa: E402
from xmd.feeds.parse import Entry, Parsed  # noqa: E402
from xmd.feeds.store import FeedStore  # noqa: E402

NOW = datetime.now(timezone.utc)


def _feeds(tmp_path, *entries):
    (tmp_path / "sources").mkdir(exist_ok=True)
    (tmp_path / "sources" / "rss.md").write_text(
        "substack:example | name:Example Econ\nhttps://quiet.example.org/feed | readlater:off\n", encoding="utf-8")
    store = FeedStore(tmp_path / "feeds.db")
    feeds = [Feed(url="https://example.substack.com/feed"), Feed(url="https://quiet.example.org/feed")]
    store.sync(feeds, NOW)
    store.record(Fetched(url=feeds[0].url, status="ok"), Parsed(title="Econ", entries=list(entries)), NOW)
    return store


def _post(key, title="Why rates stay high", subtitle="The Fed's next move"):
    return Entry(key=key, url=f"https://example.substack.com/p/{key}", title=title, subtitle=subtitle,
                 published=NOW - timedelta(hours=2))


def test_the_block_opens_the_brief_the_fragment_sits_beside_it_and_both_are_marked(tmp_path, monkeypatch, capsys):
    store = _feeds(tmp_path, _post("rates"), _post("js", title="JavaScript: a primer"))
    monkeypatch.chdir(tmp_path)
    _pitch, brief, _manifest, _ = _run(tmp_path, monkeypatch, "unusual_whales\ndave\n")
    lines = brief.splitlines()
    assert lines[0].startswith("# Daily brief — ")
    assert lines[2].startswith("**") and "lines" in lines[2]  # the size line stays second
    assert lines[4] == "## 📰 New to read — 2"
    assert "- [Why rates stay high](https://example.substack.com/p/rates) — Example Econ · The Fed's next move" in brief
    assert not blocked(brief)
    digests = tmp_path / "digests"
    brief_name = next(digests.glob("*-brief.md")).name
    fragment = digests / brief_name.replace("-brief.md", "-readlater.md")
    assert fragment.read_text(encoding="utf-8").splitlines() == [
        f"- [ ] [Why rates stay high](https://example.substack.com/p/rates) — Example Econ · "
        f"{(NOW - timedelta(hours=2)).astimezone(assemble_brief.load_config('sources.yaml').tz).date()}"]
    assert "feeds: 2 new to read, 1 for Read later in" in capsys.readouterr().out
    assert store.pending() == []


def test_with_feeds_listed_and_nothing_new_the_brief_is_daily_with_no_block_and_no_fragment(tmp_path, monkeypatch):
    store = _feeds(tmp_path)
    monkeypatch.chdir(tmp_path)
    _pitch, brief, _manifest, _ = _run(tmp_path, monkeypatch, "unusual_whales\ndave\n")
    assert brief.startswith("# Daily brief — ") and "New to read" not in brief
    assert list((tmp_path / "digests").glob("*-readlater*.md")) == [] and store.pending() == []


def test_the_fragment_name_never_says_brief():
    assert assemble_brief.readlater_path(
        assemble_brief.Path("/d/2026-12-09-6pm-24h-keep30-brief-2.md")).name == "2026-12-09-6pm-24h-keep30-readlater-2.md"
    assert assemble_brief.readlater_path(assemble_brief.Path("/d/mine.md")).name == "mine-readlater.md"
