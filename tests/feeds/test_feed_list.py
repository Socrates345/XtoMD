import logging

from xmd.feeds.config import Feed, expand, expand_channel, feed_paths, read_feed_list, read_feeds, uncomment


def test_shorthands_expand_to_the_feed_and_anything_else_must_be_a_web_link():
    assert expand("substack:Example-Econ") == "https://example-econ.substack.com/feed"
    assert expand("youtube:UCabcdefghijklmnopqrstuv") == \
        "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv"
    assert expand("<https://blog.example.org/feed>") == "https://blog.example.org/feed"
    assert expand("javascript:alert(1)") is None
    assert expand("blog.example.org/feed") is None


def test_a_comment_starts_only_at_the_line_or_after_a_space_so_urls_keep_their_slashes_and_fragments():
    assert uncomment("https://a.example/feed // mine") == "https://a.example/feed "
    assert uncomment("https://a.example/#section") == "https://a.example/#section"
    assert uncomment("// all of it") == ""
    assert uncomment('x | hide: "#ad" # a note') == 'x | hide: "#ad" '


def test_the_list_reads_like_x_md_with_feeds_for_handles(tmp_path, caplog):
    rss = tmp_path / "rss.md"
    rss.write_text(
        "﻿// feeds\n"
        "substack:example | name:Example Econ | priority:high\n"
        "https://blog.example.org/feed // a comment\n"
        "\n"
        "## Video | readlater:off | hide:shorts\n"
        "youtube:UCabcdefghijklmnopqrstuv | only:interview\n"
        "https://blog.example.org/feed\n"  # listed twice
        "not a feed\n"
        "https://a.example/rss | readlater:on | prority:high\n",
        encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        feeds = read_feed_list(rss)
    assert feeds == [
        Feed(url="https://example.substack.com/feed", name="Example Econ", priority=True, platform="substack"),
        Feed(url="https://blog.example.org/feed"),
        Feed(url="https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv", group="video",
             readlater=False, only=("interview",), hide=("shorts",), platform="youtube"),
        Feed(url="https://a.example/rss", group="video", readlater=True, hide=("shorts",)),
    ]
    said = caplog.text
    assert "listed twice" in said and "'not a feed' is not a feed address" in said
    assert "sources/rss.md: unknown option 'prority:high'" in said


def test_no_list_is_no_feeds(tmp_path):
    assert read_feed_list(tmp_path / "rss.md") == []


def test_the_list_sits_next_to_x_md_and_the_database_next_to_xmd_db(tmp_path):
    config = tmp_path / "sources.yaml"
    config.write_text("sources_dir: lists\nstorage: data/xmd.db\ndigest_dir: out\n", encoding="utf-8")
    paths = feed_paths(config)
    assert paths.feed_list == tmp_path / "lists" / "rss.md"
    assert paths.db.name == "feeds.db" and paths.db.parent.name == "data"
    assert str(paths.digests) == "out"


CHANNEL = "https://www.youtube.com/feeds/videos.xml?channel_id=UCabcdefghijklmnopqrstuv"


def test_a_channel_is_its_at_name_its_page_or_its_id_and_nothing_else():
    assert expand_channel("@Some_Channel.tv") == "https://www.youtube.com/@Some_Channel.tv"
    assert expand_channel("https://www.youtube.com/@Some_Channel.tv/") == "https://www.youtube.com/@Some_Channel.tv"
    assert expand_channel("youtube.com/@abc") == "https://www.youtube.com/@abc"
    assert expand_channel("@Вася_Канал") == "https://www.youtube.com/@Вася_Канал"  # any script, as YouTube allows
    assert expand_channel("https://www.youtube.com/@%D0%92%D0%B0%D1%81%D1%8F") == "https://www.youtube.com/@Вася"
    assert expand_channel("youtube:UCabcdefghijklmnopqrstuv") == CHANNEL
    assert expand_channel("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv") == CHANNEL
    assert expand_channel(CHANNEL) == CHANNEL
    for other in ("@ab", "@has space", "https://evil.example/@abc", "substack:example", "javascript:alert(1)",
                  "https://www.youtube.com/watch?v=abc"):
        assert expand_channel(other) is None, other


def test_yt_md_reads_like_rss_md_and_both_lists_make_one(tmp_path, caplog):
    (tmp_path / "sources.yaml").write_text("sources_dir: s\nstorage: xmd.db\n", encoding="utf-8")
    (tmp_path / "s").mkdir()
    (tmp_path / "s" / "rss.md").write_text("substack:example\nyoutube:UCabcdefghijklmnopqrstuv\n", encoding="utf-8")
    (tmp_path / "s" / "yt.md").write_text(
        "## AI | readlater:off\n@first_channel | priority:high\n\n// a comment\nyoutube:UCabcdefghijklmnopqrstuv\n"
        "https://blog.example.org/feed\n@second | page:/x/\n", encoding="utf-8")
    paths = feed_paths(tmp_path / "sources.yaml")
    assert paths.yt_list == tmp_path / "s" / "yt.md"
    with caplog.at_level(logging.WARNING):
        feeds = read_feeds(paths)
    assert [f.url for f in feeds] == ["https://example.substack.com/feed", CHANNEL,
                                      "https://www.youtube.com/@first_channel", "https://www.youtube.com/@second"]
    first = feeds[2]
    assert (first.group, first.priority, first.readlater, first.platform) == ("ai", True, False, "youtube")
    said = caplog.text
    assert "in sources/rss.md too" in said and "'https://blog.example.org/feed' is not a YouTube channel" in said
    assert "sources/yt.md: unknown option 'page:/x/'" in said


def test_recap_is_for_a_feeds_own_line_in_rss_md_only(tmp_path, caplog):
    rss, yt = tmp_path / "rss.md", tmp_path / "yt.md"
    rss.write_text("## news | recap:on\nhttps://a.example/rss | recap:on\nhttps://b.example/rss\n", encoding="utf-8")
    yt.write_text("@example_channel | recap:on\n", encoding="utf-8")
    assert [f.recap for f in read_feed_list(rss)] == [True, False]
    assert "unknown option 'recap:on' on group 'news'" in caplog.text
    assert [f.recap for f in read_feed_list(yt, youtube=True)] == [False]
