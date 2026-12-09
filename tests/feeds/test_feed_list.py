import logging

from xmd.feeds.config import Feed, expand, feed_paths, read_feed_list, uncomment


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
