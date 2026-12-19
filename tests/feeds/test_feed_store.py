from contextlib import closing
from datetime import datetime, timedelta, timezone

import httpx
from helpers import Web, feed, fixture, resolver

from xmd.core.gate import blocked
from xmd.feeds import announce as announcing, run
from xmd.feeds.announce import HEADING, _problems, prepare
from xmd.feeds.briefs import write_briefs
from xmd.feeds.config import Feed, feed_paths, read_feeds
from xmd.feeds.fetch import Fetched
from xmd.feeds.parse import Entry, Parsed
from xmd.feeds.store import FeedStore

NOW = datetime(2026, 12, 9, 17, 0, tzinfo=timezone.utc)
BLOG = Feed(url="https://blog.example.org/feed")


def _store(tmp_path, *feeds) -> FeedStore:
    store = FeedStore(tmp_path / "feeds.db")
    store.sync(list(feeds), NOW)
    return store


def _post(key, hours_old, url=None, title=None, subtitle=""):
    return Entry(key=key, url=url or f"https://blog.example.org/{key}", title=title or key.title(),
                 subtitle=subtitle, published=NOW - timedelta(hours=hours_old))


def _fetch(store, feed_, *entries, when=NOW):
    return store.record(Fetched(url=feed_.url, status="ok"), Parsed(title="Example Blog", entries=list(entries)), when)


def test_a_first_fetch_announces_only_the_last_day_and_never_the_back_catalogue(tmp_path):
    store = _store(tmp_path, BLOG)
    assert _fetch(store, BLOG, _post("today", 3), _post("last-week", 24 * 6), _post("old", 24 * 400)) == 1
    assert [r["key"] for r in store.pending()] == ["today"]


def test_later_a_post_is_new_once_and_a_stale_one_first_seen_late_is_not(tmp_path):
    store = _store(tmp_path, BLOG)
    _fetch(store, BLOG, _post("a", 2))
    later = NOW + timedelta(days=1)
    assert _fetch(store, BLOG, _post("a", 2), _post("b", 1), _post("ancient", 24 * 30), when=later) == 1
    assert [r["key"] for r in store.pending()] == ["a", "b"]
    store.mark([r["id"] for r in store.pending()], later)
    assert store.pending() == []
    assert _fetch(store, BLOG, _post("a", 2), _post("b", 1), when=later) == 0


def test_a_post_whose_guid_changes_but_link_stays_is_the_same_post(tmp_path):
    store = _store(tmp_path, BLOG)
    _fetch(store, BLOG, _post("a", 1, url="https://blog.example.org/p?utm_source=x"))
    assert _fetch(store, BLOG, _post("a-new-guid", 1, url="https://blog.example.org/p")) == 0


def test_failures_back_off_retry_after_is_honoured_and_success_resets(tmp_path):
    store = _store(tmp_path, BLOG)
    store.record(Fetched(url=BLOG.url, status="error", error="HTTP 500"), None, NOW)
    assert store.due([BLOG], NOW) == [] and store.due([BLOG], NOW + timedelta(hours=1))
    store.record(Fetched(url=BLOG.url, status="error", error="HTTP 500"), None, NOW)
    assert store.due([BLOG], NOW + timedelta(hours=1)) == []  # second failure in a row: 2 hours
    store.record(Fetched(url=BLOG.url, status="error", error="HTTP 429", retry_after=86400 * 30), None, NOW)
    assert store.due([BLOG], NOW + timedelta(days=6)) == [] and store.due([BLOG], NOW + timedelta(days=7, minutes=1))
    _fetch(store, BLOG)
    row = store.feed_rows()[BLOG.url]
    assert row["failures"] == 0 and row["last_status"] == "ok" and store.due([BLOG], NOW)


def test_what_its_feed_stopped_listing_is_forgotten_after_ninety_days_and_a_dropped_feed_too(tmp_path):
    store = _store(tmp_path, BLOG, Feed(url="https://gone.example.org/feed"))
    _fetch(store, BLOG, _post("a", 1))
    store.forget(NOW + timedelta(days=91))
    assert store.feed_rows() == {} and store.pending() == []


def test_the_block_is_grouped_escaped_capped_and_says_what_failed(tmp_path):
    feeds = [Feed(url=BLOG.url, name="Blog *one*"),
             Feed(url="https://example.substack.com/feed", group="econ", priority=True),
             Feed(url="https://quiet.example.org/feed", group="econ", readlater=False)]
    store = _store(tmp_path, *feeds)
    _fetch(store, feeds[0], *[_post(f"p{k}", 1) for k in range(12)])
    store.record(Fetched(url=feeds[1].url, status="ok"), Parsed(title="Example Econ", entries=[
        _post("rates", 1, url="https://example.substack.com/p/rates", title="Rates <img src=x onerror=alert(1)>",
              subtitle="The Fed's [next](javascript:alert(1)) move")]), NOW)
    store.record(Fetched(url=feeds[2].url, status="error", error="HTTP 404"), None, NOW)
    out = prepare(store.pending(), feeds, store.feed_rows())
    text = "\n".join(out.block)
    assert out.block[0] == f"{HEADING} — 13"
    assert text.count("- [ ] [P") == 12 and "more" not in text  # every post: nothing else lists them
    assert "- [ ] [P0](https://blog.example.org/p0) — Blog \\*one\\*" in text
    assert "**econ**" in text and "Rates &lt;img src=x onerror=alert(1)&gt;" in text
    assert "*Feeds not fetched: quiet.example.org (HTTP 404)*" in text
    assert not blocked(text) and "<img" not in text


def test_gate_words_are_withheld_and_a_gate_link_never_reaches_read_later(tmp_path):
    store = _store(tmp_path, BLOG)
    _fetch(store, BLOG, _post("a", 1, title="Why JavaScript: the good parts"),
           _post("b", 1, url="https://blog.example.org/b?x=$=1", title="Fine title", subtitle="costs $=5"))
    out = prepare(store.pending(), [BLOG], store.feed_rows())
    text = "\n".join(out.block)
    assert not blocked(text)
    assert "[title withheld (blocked pattern)](https://blog.example.org/a) — Example Blog" in text
    assert "Fine title (link withheld)" in text
    assert len(out.announced) == 2


def test_only_hide_and_duplicates_across_feeds_are_marked_but_not_shown(tmp_path):
    other = Feed(url="https://example.substack.com/feed", hide=("sponsored",))
    store = _store(tmp_path, BLOG, other)
    _fetch(store, BLOG, _post("shared", 1, url="https://blog.example.org/shared"))
    store.record(Fetched(url=other.url, status="ok"), Parsed(entries=[
        _post("copy", 1, url="https://blog.example.org/shared?utm_source=x"),
        _post("ad", 1, url="https://example.substack.com/ad", title="Sponsored: buy")]), NOW)
    out = prepare(store.pending(), [BLOG, other], store.feed_rows())
    assert out.shown == 1 and len(out.announced) == 3


def announce(config):
    """What the next RSS brief would say, nothing marked: the posts still wait."""
    paths = feed_paths(config)
    if not paths.db.exists():
        return prepare([], [], {})
    store = FeedStore(paths.db)
    return prepare(store.pending(), read_feeds(paths), store.feed_rows())


def test_update_then_a_feeds_brief_end_to_end(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "rss.md").write_text(
        "https://blog.example.org/feed\nsubstack:example | name:Example Econ\nhttps://inside.example.org/feed\n",
        encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\ndigest_dir: {tmp_path / 'digests'}\n", encoding="utf-8")
    web = Web()
    web.add("blog.example.org", "/feed", lambda r: httpx.Response(304) if r.headers.get("if-none-match")
            else feed(fixture("rss2.xml"), etag='"v1"'))
    web.add("example.substack.com", "/feed", feed(fixture("substack.xml")))
    with web.client() as client:
        report = run.update(config, NOW, client, resolver)
    assert (report.listed, report.asked, report.new) == (3, 3, 2) and report.failed == \
        ["https://inside.example.org/feed: blocked address"]
    assert announce(config).shown == 2
    written, failed = write_briefs(config, NOW)
    assert failed == [] and [(w.kind, w.shown) for w in written] == [("rss", 2)]
    lines = written[0].brief.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# RSS brief — 2026-12-09" and lines[2] == "**2 new from 2 feeds**"
    assert lines[4] == f"{HEADING} — 2"
    assert written[0].brief.name.endswith("-rss-brief.md")
    assert announce(config).shown == 0 and write_briefs(config, NOW) == ([], [])  # said once
    with web.client() as client:
        again = run.update(config, NOW + timedelta(minutes=30), client, resolver)
    assert again.unchanged == 1 and again.asked == 2  # the blocked one is backing off


def test_without_a_feed_list_nothing_happens_and_no_database_is_made(tmp_path):
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\n", encoding="utf-8")
    assert run.update(config, NOW).listed == 0
    assert announce(config).block == [] and write_briefs(config, NOW) == ([], [])
    assert not (tmp_path / "feeds.db").exists()


def _listing(tmp_path, text):
    (tmp_path / "sources").mkdir(exist_ok=True)
    (tmp_path / "sources" / "rss.md").write_text(text, encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\n", encoding="utf-8")
    return config


def _html(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "text/html; charset=utf-8"})


def test_a_listed_sites_page_gets_its_feed_found_read_and_asked_instead_from_then_on(tmp_path):
    config = _listing(tmp_path, "https://blog.example.org/\n")
    web = Web()
    web.add("blog.example.org", "/", _html(fixture("page.html")))
    web.add("blog.example.org", "/feed.xml", feed(fixture("rss2.xml")))
    with web.client() as client:
        report = run.update(config, NOW, client, resolver)
    assert report.failed == [] and [r.url.path for r in web.seen] == ["/", "/feed.xml"]  # the page asked once
    row = FeedStore(tmp_path / "feeds.db").feed_rows()["https://blog.example.org/"]
    assert (row["found_url"], row["last_status"]) == ("https://blog.example.org/feed.xml", "ok")
    assert (tmp_path / "sources" / "rss.md").read_text(encoding="utf-8") == "https://blog.example.org/\n"  # untouched
    web.seen.clear()
    with web.client() as client:
        again = run.update(config, NOW + timedelta(minutes=30), client, resolver)
    assert again.failed == [] and [r.url.path for r in web.seen] == ["/feed.xml"]  # the page is not asked again


def test_a_site_with_no_feed_has_its_page_watched_and_a_link_that_appears_later_is_new(tmp_path):
    config = _listing(tmp_path, "https://blog.example.org/\n")
    index = fixture("page_index.html")
    web = Web()
    web.add("blog.example.org", "/", lambda r: _html(index))  # no feed anywhere: /feed, /rss... answer 404
    with web.client() as client:
        report = run.update(config, NOW, client, resolver)
    assert report.failed == [] and report.new == 0  # the links already there are not news
    row = FeedStore(tmp_path / "feeds.db").feed_rows()["https://blog.example.org/"]
    assert (row["found_url"], row["found_page"], row["last_status"]) == ("", "/Post/", "ok")
    assert (tmp_path / "sources" / "rss.md").read_text(encoding="utf-8") == "https://blog.example.org/\n"

    index = index.replace(b"<main>", b'<main><article><h2><a href="/Post/fourth">A fourth one</a></h2></article>')
    web.seen.clear()
    with web.client() as client:
        again = run.update(config, NOW + timedelta(days=1), client, resolver)
    assert again.new == 1 and [r.url.path for r in web.seen] == ["/"]  # read as a page, no lookup again
    assert "A fourth one" in "\n".join(announce(config).block)


def test_a_page_with_neither_feed_nor_posts_fails_and_says_why_and_from_where(tmp_path):
    config = _listing(tmp_path, "https://www.example.com/feed\n")
    web = Web()
    web.add("www.example.com", "/feed", _html(b"<html><body>Just a moment...</body></html>"))
    with web.client() as client:
        report = run.update(config, NOW, client, resolver)
    assert report.failed == ["https://www.example.com/feed: not a feed (text/html from https://www.example.com/feed),"
                             " and no feed found behind it"]
    row = FeedStore(tmp_path / "feeds.db").feed_rows()["https://www.example.com/feed"]
    assert (row["found_url"], row["found_page"], row["last_status"]) == ("", "", "error")


def test_a_database_made_before_the_found_feed_column_is_brought_up_to_date(tmp_path):
    import sqlite3

    from xmd.feeds.store import _MIGRATIONS

    with closing(sqlite3.connect(tmp_path / "feeds.db")) as db:
        db.executescript(f"{_MIGRATIONS[0]}; PRAGMA user_version = 1;")
        db.execute("INSERT INTO feeds (url, listed_at) VALUES ('https://blog.example.org/feed', '2026-12-09')")
        db.commit()
    rows = FeedStore(tmp_path / "feeds.db").feed_rows()
    assert rows["https://blog.example.org/feed"]["found_url"] == ""


def test_a_feed_the_run_had_no_time_for_is_no_failure_and_goes_first_next_time(tmp_path):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "rss.md").write_text("https://blog.example.org/feed\n", encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\n", encoding="utf-8")
    web = Web()
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml")))
    with web.client() as client:
        late = run.update(config, NOW, client, resolver, run_seconds=0)
        store = FeedStore(feed_paths(config).db)
        row = store.feed_rows()[BLOG.url]
        assert (late.asked, late.not_reached, late.failed) == (0, 1, []) and "1 not reached in time" in late.line()
        assert row["failures"] == 0 and row["last_fetch_at"] is None and row["next_fetch_at"] is None
        assert run.update(config, NOW, client, resolver).asked == 1  # at once, no backoff


def test_the_feed_asked_longest_ago_is_due_first(tmp_path):
    feeds = [Feed(url=f"https://blog.example.org/{k}") for k in "abc"]
    store = _store(tmp_path, *feeds)
    _fetch(store, feeds[0], when=NOW)
    _fetch(store, feeds[1], when=NOW - timedelta(hours=3))
    assert [r["url"][-1] for r in store.due(feeds, NOW)] == ["c", "b", "a"]


def test_a_failed_channel_is_named_by_its_handle_and_the_unfetched_are_counted(tmp_path):
    feeds = [Feed(url=f"https://www.youtube.com/@{n}", platform="youtube") for n in ("gone", "later", "later2")]
    store = _store(tmp_path, *feeds)
    store.record(Fetched(url=feeds[0].url, status="error", error="HTTP 404"), None, NOW)
    text = "\n".join(_problems(feeds, store.feed_rows()))
    assert "@gone (HTTP 404)" in text and "waiting for their first fetch: 2" in text and "@later" not in text


def test_posts_past_the_cap_wait_for_the_next_brief_and_readlater_off_has_no_box(tmp_path, monkeypatch):
    monkeypatch.setattr(announcing, "IN_BLOCK", 2)
    plain = Feed(url=BLOG.url, readlater=False)
    store = _store(tmp_path, plain)
    _fetch(store, plain, *[_post(f"p{k}", 1) for k in range(3)])
    first = prepare(store.pending(), [plain], store.feed_rows())
    assert first.shown == 2 and first.block[-1] == "- … and 1 more, in the next brief"
    assert first.block[2].startswith("- [P0](")
    store.mark(first.announced, NOW)
    assert "[P2](" in "\n".join(prepare(store.pending(), [plain], store.feed_rows()).block)


def test_a_recap_feed_without_a_model_lists_a_title_per_line_and_the_others_keep_theirs(tmp_path):
    other = Feed(url="https://example.substack.com/feed")
    news = Feed(url=BLOG.url, name="Example News", recap=True)
    store = _store(tmp_path, news, other)
    _fetch(store, news, _post("a", 1, subtitle="words left out"), _post("b", 1, title="Why JavaScript: the good parts"))
    _fetch(store, other, _post("c", 1, url="https://example.substack.com/p/c", subtitle="kept"))
    out = prepare(store.pending(), [news, other], store.feed_rows())
    assert out.block[2:] == [
        "- **Example News** · 2 new",
        "  - [A](https://blog.example.org/a)",
        "  - [title withheld (blocked pattern)](https://blog.example.org/b)",
        "- [ ] [C](https://example.substack.com/p/c) — Example Blog · kept"]
    assert out.shown == 3 and out.sources == 2 and len(out.announced) == 3  # counted and said once, like any post


def test_a_recap_title_is_shortened_and_a_comments_only_subtitle_is_left_out(tmp_path):
    news = Feed(url=BLOG.url, name="Example News", recap=True)
    other = Feed(url="https://example.substack.com/feed")
    store = _store(tmp_path, news, other)
    _fetch(store, news, _post("a", 1, title="word " * 40))
    _fetch(store, other, _post("c", 1, url="https://example.substack.com/p/c", subtitle="Comments"),
           _post("d", 1, url="https://example.substack.com/p/d", subtitle="12 comments"))
    block = prepare(store.pending(), [news, other], store.feed_rows()).block
    recap_line = block[3]
    assert len(recap_line.split("](")[0]) <= announcing.RECAP_TITLE + 6
    assert block[4:6] == ["- [ ] [C](https://example.substack.com/p/c) — Example Blog",
                          "- [ ] [D](https://example.substack.com/p/d) — Example Blog"]
