"""The X brief carries no feeds: they have briefs of their own (xmd/feeds/briefs.py, written by make_brief.py)."""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))  # the scripts are run from a checkout
sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_ad_check, next to this file

from test_ad_check import _run  # noqa: E402  (the same small world: three tweets, a fake model)

from xmd.feeds.config import Feed  # noqa: E402
from xmd.feeds.fetch import Fetched  # noqa: E402
from xmd.feeds.parse import Entry, Parsed  # noqa: E402
from xmd.feeds.store import FeedStore  # noqa: E402

NOW = datetime.now(timezone.utc)


def test_the_x_brief_says_nothing_of_the_feeds_and_leaves_their_news_to_their_own_brief(tmp_path, monkeypatch):
    (tmp_path / "sources").mkdir(exist_ok=True)
    (tmp_path / "sources" / "rss.md").write_text("substack:example | name:Example Econ\n", encoding="utf-8")
    store = FeedStore(tmp_path / "feeds.db")
    feed = Feed(url="https://example.substack.com/feed")
    store.sync([feed], NOW)
    post = Entry(key="rates", url="https://example.substack.com/p/rates", title="Why rates stay high",
                 subtitle="The Fed's next move", published=NOW - timedelta(hours=2))
    store.record(Fetched(url=feed.url, status="ok"), Parsed(title="Econ", entries=[post]), NOW)
    monkeypatch.chdir(tmp_path)

    _pitch, brief, _manifest, _ = _run(tmp_path, monkeypatch, "unusual_whales\ndave\n")

    assert brief.startswith("# X brief — ") and "New to read" not in brief and "Why rates stay high" not in brief
    assert list((tmp_path / "digests").rglob("*-readlater*.md")) == []
    assert [p.name.endswith("-X-brief.md") for p in (tmp_path / "digests").glob("*-brief*.md")] == [True]
    assert len(store.pending()) == 1  # still waiting for the feeds brief
