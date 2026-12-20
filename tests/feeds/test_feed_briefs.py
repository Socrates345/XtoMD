"""The feeds' own briefs: news to read in one, videos in the other, each post a task to tick, said once."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from xmd.core.gate import blocked
from xmd.feeds.briefs import kind_of, write_briefs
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


def test_posts_and_videos_get_a_brief_each_and_no_other_file(tmp_path):
    config, store = _world(tmp_path)
    _news(store, BLOG, "Why rates stay high", "Release notes")
    _news(store, CHANNEL, "A video", feed_title="Example Channel")

    written, failed = write_briefs(config, NOW)

    assert failed == []
    by_kind = {w.kind: w for w in written}
    assert by_kind["rss"].brief.name == "2026-12-17-6pm-rss-brief.md"
    assert by_kind["youtube"].brief.name == "2026-12-17-6pm-youtube-brief.md"
    feeds = by_kind["rss"].brief.read_text(encoding="utf-8")
    videos = by_kind["youtube"].brief.read_text(encoding="utf-8")
    assert feeds.splitlines()[:5] == ["# RSS brief — 2026-12-17", "", "**2 new from 1 feed**", "",
                                      "## 📰 New to read — 2"]
    assert videos.splitlines()[:5] == ["# YouTube brief — 2026-12-17", "", "**1 new from 1 channel**", "",
                                       "## 📺 New to watch — 1"]
    assert "A video" not in feeds and "Why rates stay high" not in videos
    assert feeds.count("\n- [ ] [") == 2 and "\n\n[A video](" in videos and "- [ ]" not in videos
    assert len(list((tmp_path / "digests").rglob("*"))) == 2  # the two briefs, nothing beside them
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
    assert second.brief.name == "2026-12-17-6pm-rss-brief-2.md"


def test_one_kind_failing_costs_the_other_nothing_and_its_posts_wait(tmp_path, monkeypatch):
    config, store = _world(tmp_path)
    _news(store, BLOG, "A post")
    _news(store, CHANNEL, "A video")
    from xmd.feeds import briefs
    real = briefs.render

    def render(kind, announced, now):
        if kind == "rss":
            raise OSError("disk full")
        return real(kind, announced, now)

    monkeypatch.setattr(briefs, "render", render)
    written, failed = write_briefs(config, NOW)
    assert [w.kind for w in written] == ["youtube"] and failed == ["rss: OSError: disk full"]
    assert [r["title"] for r in store.pending()] == ["A post"]


def test_a_files_kind_is_read_from_its_name():
    assert kind_of("2026-12-17-6pm-24h-brief.md") == "x"
    assert kind_of("2026-12-17-6pm-24h-keep30-brief-2.md") == "x"
    assert kind_of("2026-12-17-6pm-24h-X-brief.md") == "x"
    assert kind_of("2026-12-17-6pm-rss-brief.md") == "rss"
    assert kind_of("2026-12-17-6pm-feeds-brief-2.md") == "rss"  # its name until 2026-12-19
    assert kind_of("2026-12-17-6pm-youtube-brief-3.md") == "youtube"


def test_every_video_listed_is_a_paragraph_with_its_summary_and_thumbnail(tmp_path):
    config, store = _world(tmp_path)
    links = ["https://www.youtube.com/watch?v=abcdefghijk", "https://www.youtube.com/shorts/-bcdefghij_"]
    store.record(Fetched(url=CHANNEL, status="ok"), Parsed(title="Example Channel", entries=[
        Entry(key=u, url=u, title=f"Video {k}", subtitle="What it is about", published=NOW - timedelta(hours=1)) for k, u in enumerate(links)]), NOW)
    store.record(Fetched(url=BLOG, status="ok"), Parsed(title="Econ", entries=[
        Entry(key="x", url="https://youtu.be/zzzzzzzzzzz", title="A talk", published=NOW - timedelta(hours=1))]), NOW)
    by_kind = {w.kind: w for w in write_briefs(config, NOW)[0]}
    videos = by_kind["youtube"].brief.read_text(encoding="utf-8")
    for link, video in zip(links, ("abcdefghijk", "-bcdefghij_")):
        assert f"\n\n![|400](https://i.ytimg.com/vi/{video}/mqdefault.jpg)\n[Video " in videos
        assert f"]({link}) — Example Channel · What it is about\n" in videos
    assert "![" not in by_kind["rss"].brief.read_text(encoding="utf-8")
    assert videos.count("\n[Video ") == 2 and "- [ ]" not in videos and "\n\n\n" not in videos


def test_a_video_has_its_invidious_link_under_its_youtube_link(tmp_path):
    config, store = _world(tmp_path)
    links = ["https://www.youtube.com/watch?v=abcdefghijk", "https://www.youtube.com/shorts/-bcdefghij_",
             "https://www.youtube.com/playlist?list=abc"]
    store.record(Fetched(url=CHANNEL, status="ok"), Parsed(title="Example Channel", entries=[
        Entry(key=u, url=u, title="A video", subtitle="", published=NOW - timedelta(hours=1)) for u in links]), NOW)
    _news(store, BLOG, "A post")
    by_kind = {w.kind: w.brief.read_text(encoding="utf-8") for w in write_briefs(config, NOW)[0]}
    videos = by_kind["youtube"]
    for link, video in zip(links, ("abcdefghijk", "-bcdefghij_")):
        assert f"]({link}) — Example Channel\n[Invidious](https://redirect.invidious.io/watch?v={video})\n" in videos
    assert videos.count("[Invidious]") == 2  # none for a link that is no video
    assert "invidious" not in by_kind["rss"].lower()


def test_the_web_page_keeps_a_thumbnail_in_its_videos_item():
    from xmd.web.brief_view import render

    html = render("- [ ] [A](https://a.example/1)\n  ![](https://i.ytimg.com/vi/abcdefghijk/mqdefault.jpg)\n- B")
    assert html.count("<ul>") == 1 and html.count("<li>") == 2 and 'class="pic"' in html and "<img" not in html
    assert '<li>☐ <a href="https://a.example/1"' in html


def test_the_web_page_does_not_show_a_thumbnails_width():
    from xmd.web.brief_view import render

    html = render("![|400](https://i.example/1.jpg)\n[A](https://a.example/1)\n\n![A cat|400](https://i.example/2.jpg)")
    assert html.count("<p>") == 2 and "400" not in html and ">picture</a>" in html and ">picture: A cat</a>" in html


def test_videos_stay_apart_from_their_groups_name(tmp_path):
    config, store = _world(tmp_path, yt=f"## Talks\n{CHANNEL}\n")
    _videos(store, ("One", "", 1), ("Two", "", 1))
    block = _youtube_brief(config).split("## 📺 New to watch — 2\n\n")[1]
    assert [part.split("\n")[k > 0].split("]")[0] for k, part in enumerate(block.strip().split("\n\n"))] == ["**talks**", "[One", "[Two"]


def _videos(store, *videos, channel="Example Channel"):
    """(title, subtitle, hours old) each, as one channel's videos."""
    store.record(Fetched(url=CHANNEL, status="ok"), Parsed(title=channel, entries=[
        Entry(key=f"v{k}", url=f"https://www.youtube.com/watch?v=video{k:06d}", title=title, subtitle=subtitle,
              published=NOW - timedelta(hours=hours)) for k, (title, subtitle, hours) in enumerate(videos)]), NOW)


def _youtube_brief(config):
    return {w.kind: w for w in write_briefs(config, NOW)[0]}["youtube"].brief.read_text(encoding="utf-8")


def test_shorts_come_after_every_groups_videos(tmp_path):
    other = "https://www.youtube.com/@another_channel"
    config, store = _world(tmp_path, yt=f"## Talks\n{CHANNEL}\n## Music\n{other}\n")
    for feed, name, ids in ((CHANNEL, "First", ("shorts/aaaaaaaaaaa", "watch?v=bbbbbbbbbbb")),
                            (other, "Second", ("watch?v=ccccccccccc", "shorts/ddddddddddd"))):
        store.record(Fetched(url=feed, status="ok"), Parsed(title=name, entries=[
            Entry(key=i, url=f"https://www.youtube.com/{i}", title=i[-3:], published=NOW - timedelta(hours=1))
            for i in ids]), NOW)
    videos, shorts = _youtube_brief(config).split("\n\n### 🎬 Shorts — 2\n\n")
    assert "New to watch — 4" in videos and "[bbb]" in videos and "[ccc]" in videos and "/shorts/" not in videos
    assert shorts.index("[aaa]") < shorts.index("[ddd]") and "youtube.com/watch?v=" not in shorts and shorts.count("![|400]") == 2


def test_a_channel_posting_many_videos_a_day_has_three_thumbnails_and_the_rest_as_links(tmp_path):
    config, store = _world(tmp_path)
    _videos(store, *[(f"Clip {k}", "about it", 1) for k in range(5)], ("Yesterday's", "", 20))
    videos = _youtube_brief(config)
    assert videos.count("mqdefault.jpg") == 4  # three of today's, and yesterday's own
    assert "\n\n**Example Channel** · 2 more that day\n[Clip 3](https://www.youtube.com/watch?v=video000003)" \
           " · [Clip 4](https://www.youtube.com/watch?v=video000004)\n" \
           "Invidious: [1](https://redirect.invidious.io/watch?v=video000003)" \
           " · [2](https://redirect.invidious.io/watch?v=video000004)\n" in videos
    assert "## 📺 New to watch — 6" in videos


def test_an_albums_art_tracks_are_one_item_with_one_cover(tmp_path):
    config, store = _world(tmp_path)
    art = "Provided to YouTube by Label Co {} · Example Artist Night Drive ℗ 2026 Example Artist Released on: 2026-12-17"
    _videos(store, *[(song, art.format(song), 1) for song in ("Intro", "Night Drive", "Outro", "Bonus")],
            channel="Example Artist - Topic")
    videos = _youtube_brief(config)
    assert videos.count("mqdefault.jpg") == 1
    assert "\n\n![|400](https://i.ytimg.com/vi/video000000/mqdefault.jpg)\n" \
           "💿 **Night Drive** — Example Artist - Topic · 4 tracks\n" \
           "[Intro](https://www.youtube.com/watch?v=video000000) · [Night Drive](" in videos
    assert videos.count("https://redirect.invidious.io/watch?v=") == 4  # one per track


def test_an_album_told_by_its_titles_needs_a_music_word(tmp_path):
    config, store = _world(tmp_path)
    _videos(store, *[(f"Night Drive - Song {k} (Official Audio)", "", 1) for k in range(4)])
    videos = _youtube_brief(config)
    assert "💿 **Night Drive** — Example Channel · 4 tracks" in videos
    assert "[Song 0 (Official Audio)](" in videos
    (tmp_path / "news").mkdir()
    config2, store2 = _world(tmp_path / "news")
    _videos(store2, *[(f"BREAKING - Story {k}", "", 1) for k in range(4)])
    assert "💿" not in _youtube_brief(config2)  # a news channel's shared prefix is no album
