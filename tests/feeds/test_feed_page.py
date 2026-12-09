"""A site with no feed, watched as a page: its links under a path are its posts."""

from datetime import timedelta

import httpx
import pytest
from helpers import Web, fixture, resolver
from test_feed_store import NOW, PARIS

from xmd.feeds import run
from xmd.feeds.config import read_feed_list
from xmd.feeds.discover import NoFeed, discover, watch_page
from xmd.feeds.page import check_prefix, parse_page, suggest_prefixes
from xmd.feeds.parse import NotAFeed

BASE = "https://blog.example.org/"


def _html(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "text/html; charset=utf-8"})


def test_the_posts_are_the_sites_own_links_under_the_prefix_titled_by_their_text():
    parsed = parse_page(fixture("page_index.html"), BASE, "/Post/")
    assert [(e.title, e.url) for e in parsed.entries] == [
        ("Third & latest", "https://blog.example.org/Post/third"),  # the picture's link had no words: the headline's
        ("Second post", "https://www.blog.example.org/Post/second"),  # www. is the same site; #comments dropped
        ("First post", "https://blog.example.org/Post/first"),
    ]
    assert parsed.title == "Home - An Example Blog"
    assert all(e.published is None and e.key.startswith("url:") for e in parsed.entries)


def test_a_page_with_no_link_under_the_prefix_is_not_a_feed():
    with pytest.raises(NotAFeed, match="no link under /Articles/"):
        parse_page(fixture("page_index.html"), BASE, "/Articles/")


def test_the_suggested_prefix_is_where_most_of_the_sites_links_go():
    links = b"".join(b'<a href="/Post/p%d">Post %d</a>' % (k, k) for k in range(5))
    assert suggest_prefixes(links + b'<a href="/Tag/a">a</a>', BASE) == [("/Post/", 5)]


@pytest.mark.parametrize("prefix, ok", [("/Post/", True), ("/blog", True), ("Post/", False), ("/a b/", False),
                                        ("/x|y", False), ("", False)])
def test_a_prefix_is_a_path(prefix, ok):
    if ok:
        assert check_prefix(prefix) == prefix
    else:
        with pytest.raises(ValueError):
            check_prefix(prefix)


def test_rss_md_reads_page_and_ignores_a_prefix_that_is_no_path(tmp_path, caplog):
    path = tmp_path / "rss.md"
    path.write_text("https://blog.example.org/ | page:/Post/\nhttps://atom.example.net/ | page:Post\n",
                    encoding="utf-8")
    assert [f.page for f in read_feed_list(path)] == ["/Post/", ""]
    assert "`page:` on line 2 must be the path" in caplog.text


def test_on_the_first_fetch_nothing_is_new_and_a_link_that_appears_later_is_announced(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "rss.md").write_text("https://blog.example.org/ | page:/Post/\n", encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\n", encoding="utf-8")
    index = fixture("page_index.html")
    web = Web()
    web.add("blog.example.org", "/", lambda r: _html(index))
    with web.client() as client:
        assert run.update(config, NOW, client, resolver).new == 0
    assert run.announcement(config, PARIS).shown == 0

    index = index.replace(b"<main>", b'<main><article><h2><a href="/Post/fourth">A fourth one</a></h2></article>')
    with web.client() as client:
        assert run.update(config, NOW + timedelta(days=1), client, resolver).new == 1
    shown = run.announcement(config, PARIS)
    assert shown.shown == 1
    assert "- [A fourth one](https://blog.example.org/Post/fourth) — Home - An Example Blog" in shown.block
    assert shown.fragment[0].startswith("- [ ] [A fourth one](https://blog.example.org/Post/fourth) — ")


def test_add_suggests_the_prefix_when_there_is_no_feed_and_watches_the_page_when_given_it():
    web = Web()
    web.add("blog.example.org", "/", _html(b"".join(b'<a href="/Post/p%d">Post %d</a>' % (k, k) for k in range(4))))
    with web.client() as client:
        with pytest.raises(NoFeed) as caught:
            discover("blog.example.org", client, resolver)
        assert caught.value.prefixes == [("/Post/", 4)]
        found = watch_page("blog.example.org", "/Post/", client, resolver)
    assert (found.url, found.page, found.latest) == ("https://blog.example.org", "/Post/", ["Post 0", "Post 1", "Post 2"])


def test_a_watched_page_on_an_inside_address_is_refused():
    web = Web()
    with web.client() as client, pytest.raises(NoFeed):
        watch_page("https://inside.example.org/", "/Post/", client, resolver)
    assert web.seen == []
