from datetime import datetime, timezone

import pytest
from helpers import fixture

from xmd.feeds.parse import NotAFeed, parse_feed, plain_text


def test_rss2_entries_are_plain_words_with_their_guid_link_and_date():
    parsed = parse_feed(fixture("rss2.xml"), "https://blog.example.org/feed")
    assert parsed.title == "Example Blog"
    first = parsed.entries[0]
    assert first.key == "id:post-2"
    assert first.url == "https://blog.example.org/release-2?utm_source=rss"
    assert first.canonical_url == "https://blog.example.org/release-2"
    assert first.subtitle == "Faster sync, a new plugin API and fewer bugs."  # tags and the script gone
    assert first.published == datetime(2026, 12, 9, 8, tzinfo=timezone.utc)


def test_atom_links_resolve_against_the_feeds_own_address_and_subtitles_are_cut_to_twenty_words():
    entry = parse_feed(fixture("atom.xml"), "https://atom.example.net/feed.xml").entries[0]
    assert entry.url == "https://atom.example.net/posts/rates"
    assert entry.title == "Rates & markets"
    assert entry.subtitle.endswith("twenty…") and len(entry.subtitle.split()) == 20


def test_a_substack_subtitle_is_its_description_not_the_full_post():
    parsed = parse_feed(fixture("substack.xml"), "https://example.substack.com/feed")
    assert "substack" in parsed.generator.lower()
    entry = parsed.entries[0]
    assert entry.subtitle == "The Fed's next move, and what markets keep missing about services inflation"
    assert entry.author == "A. Writer"


@pytest.mark.parametrize("body", [
    fixture("bomb.xml"),
    fixture("page.html"),
    "<?xml version='1.0' encoding='utf-16'?><rss/>".encode("utf-16"),
    b"",
])
def test_what_is_no_feed_or_declares_entities_is_refused(body):
    with pytest.raises(NotAFeed):
        parse_feed(body, "https://a.example/feed")


def test_plain_text_keeps_words_only():
    assert plain_text("<p>a<br>b</p><style>x{}</style><img src=x onerror=alert(1)>&amp; c") == "a b & c"


def test_an_aggregators_comments_link_is_no_subtitle():
    from xmd.feeds.parse import boilerplate

    assert boilerplate("Comments") and boilerplate("42 comments") and boilerplate("Comments (7)")
    assert boilerplate("Article URL: https://a.example/x Comments URL: https://b.example/y Points: 5 # Comments: 2")
    assert not boilerplate("Comments on the new tax plan, and why they matter")
