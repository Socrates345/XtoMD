"""The feeds' own briefs: news to read in one, videos in the other, each with its Read later fragment, said once."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from xmd.core.gate import blocked
from xmd.feeds.briefs import kind_of, readlater_path, write_briefs
from xmd.feeds.config import feed_paths, read_feeds
from xmd.feeds.fetch import Fetched
from xmd.feeds.parse import Entry, Parsed
from xmd.feeds.store import FeedStore

NOW = datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)  # 18:00 in Paris
BLOG = "https://example.substack.com/feed"
CHANNEL = "https://www.youtube.com/@examplechannel"


def _world(tmp_path, rss="substack:example | name:Example Econ\n", yt="@examplechannel\n"):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "rss.md").write_text(rss, encoding="utf-8")
    (tmp_path / "sources" / "yt.md").write_text(yt, encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\ndigest_dir: {tmp_path / 'digests'}\n", encoding="utf-8")
    store = FeedStore(feed_paths(config).db)
    store.sync(read_feeds(feed_paths(config)), NOW)
    return config, store


def _news(store, url, *titles, feed_title="Econ"):
    entries = [Entry(key=t, url=f"{url.rsplit('/', 1)[0]}/p/{t.replace(' ', '-')}", title=t, subtitle="",
                     published=NOW - timedelta(hours=1)) for t in titles]
    store.record(Fetched(url=url, status="ok"), Parsed(title=feed_title, entries=entries), NOW)


def test_posts_and_videos_get_a_brief_each_with_a_fragment_beside_it(tmp_path):
    config, store = _world(tmp_path)
    _news(store, BLOG, "Why rates stay high", "Release notes")
    _news(store, CHANNEL, "A video", feed_title="Example Channel")

    written, failed = write_briefs(config, NOW)

    assert failed == []
    by_kind = {w.kind: w for w in written}
    assert by_kind["feeds"].brief.name == "2026-12-17-6pm-feeds-brief.md"
    assert by_kind["youtube"].brief.name == "2026-12-17-6pm-youtube-brief.md"
    feeds = by_kind["feeds"].brief.read_text(encoding="utf-8")
    videos = by_kind["youtube"].brief.read_text(encoding="utf-8")
    assert feeds.splitlines()[:5] == ["# Feeds brief — 2026-12-17", "", "**2 new from 1 feed**", "",
                                      "## 📰 New to read — 2"]
    assert videos.splitlines()[:5] == ["# YouTube brief — 2026-12-17", "", "**1 new from 1 channel**", "",
                                       "## 📺 New to watch — 1"]
    assert "A video" not in feeds and "Why rates stay high" not in videos
    assert by_kind["feeds"].fragment.name == "2026-12-17-6pm-feeds-readlater.md" and by_kind["feeds"].queued == 2
    assert by_kind["youtube"].fragment.read_text(encoding="utf-8").startswith("- [ ] [A video](")
    assert all("-brief" in p.name for p in (tmp_path / "digests").glob("*.md"))  # the links are in .readlater/
    assert not blocked(feeds + videos)
    assert store.pending() == [] and write_briefs(config, NOW) == ([], [])


def test_a_youtube_feed_listed_in_rss_md_goes_to_the_youtube_brief(tmp_path):
    feed = "https://www.youtube.com/feeds/videos.xml?channel_id=UC0123456789abcdefghijkl"
    config, store = _world(tmp_path, rss=f"{feed}\n", yt="")
    _news(store, feed, "Listed in rss.md")
    [written], _ = write_briefs(config, NOW)
    assert written.kind == "youtube"


def test_a_kind_with_nothing_new_writes_nothing_and_a_brief_never_replaces_another(tmp_path):
    config, store = _world(tmp_path)
    _news(store, BLOG, "First")
    [first], _ = write_briefs(config, NOW)
    assert not list(first.brief.parent.glob("*-youtube-brief*.md"))
    _news(store, BLOG, "Second")
    [second], _ = write_briefs(config, NOW)
    assert second.brief.name == "2026-12-17-6pm-feeds-brief-2.md"
    assert second.fragment.name == "2026-12-17-6pm-feeds-readlater-2.md"


def test_one_kind_failing_costs_the_other_nothing_and_its_posts_wait(tmp_path, monkeypatch):
    config, store = _world(tmp_path)
    _news(store, BLOG, "A post")
    _news(store, CHANNEL, "A video")
    from xmd.feeds import briefs
    real = briefs.render

    def render(kind, announced, now):
        if kind == "feeds":
            raise OSError("disk full")
        return real(kind, announced, now)

    monkeypatch.setattr(briefs, "render", render)
    written, failed = write_briefs(config, NOW)
    assert [w.kind for w in written] == ["youtube"] and failed == ["feeds: OSError: disk full"]
    assert [r["title"] for r in store.pending()] == ["A post"]


def test_a_files_kind_is_read_from_its_name():
    assert kind_of("2026-12-17-6pm-24h-brief.md") == "x"
    assert kind_of("2026-12-17-6pm-24h-keep30-brief-2.md") == "x"
    assert kind_of("2026-12-17-6pm-24h-X-brief.md") == "x"
    assert kind_of("2026-12-17-6pm-feeds-brief.md") == "feeds"
    assert kind_of("2026-12-17-6pm-youtube-brief-3.md") == "youtube"


def test_the_fragment_name_never_says_brief():
    assert readlater_path(Path("/d/2026-12-09-6pm-feeds-brief-2.md")).name == "2026-12-09-6pm-feeds-readlater-2.md"
    assert readlater_path(Path("/d/mine.md")) == Path("/d/.readlater/mine-readlater.md")


def test_every_video_listed_has_its_thumbnail_and_read_later_has_none(tmp_path):
    config, store = _world(tmp_path)
    links = ["https://www.youtube.com/watch?v=abcdefghijk", "https://www.youtube.com/shorts/-bcdefghij_"]
    store.record(Fetched(url=CHANNEL, status="ok"), Parsed(title="Example Channel", entries=[
        Entry(key=u, url=u, title=f"Video {k}", published=NOW - timedelta(hours=1)) for k, u in enumerate(links)]), NOW)
    store.record(Fetched(url=BLOG, status="ok"), Parsed(title="Econ", entries=[
        Entry(key="x", url="https://youtu.be/zzzzzzzzzzz", title="A talk", published=NOW - timedelta(hours=1))]), NOW)
    by_kind = {w.kind: w for w in write_briefs(config, NOW)[0]}
    videos = by_kind["youtube"].brief.read_text(encoding="utf-8")
    for link, video in zip(links, ("abcdefghijk", "-bcdefghij_")):
        assert f"]({link}) — Example Channel\n  ![](https://i.ytimg.com/vi/{video}/mqdefault.jpg)\n" in videos
    assert "![" not in by_kind["feeds"].brief.read_text(encoding="utf-8")
    fragment = by_kind["youtube"].fragment.read_text(encoding="utf-8").splitlines()
    assert len(fragment) == 2 and all(line.startswith("- [ ] [Video ") and "ytimg" not in line for line in fragment)


def test_the_web_page_keeps_a_thumbnail_in_its_videos_item():
    from xmd.web.brief_view import render

    html = render("- [A](https://a.example/1)\n  ![](https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg)\n- B")
    assert html.count("<ul>") == 1 and html.count("<li>") == 2 and 'class="pic"' in html and "<img" not in html
