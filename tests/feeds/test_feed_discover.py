import httpx
import pytest
from helpers import Web, feed, fixture, resolver

from xmd.feeds.discover import NoFeed, discover


def _page(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "text/html; charset=utf-8"})


def test_a_sites_address_leads_to_the_feed_its_page_names():
    web = Web()
    web.add("blog.example.org", "/", _page(fixture("page.html")))
    web.add("blog.example.org", "/feed.xml", feed(fixture("rss2.xml")))
    with web.client() as client:
        found = discover("blog.example.org", client, resolver)
    assert found.url == "https://blog.example.org/feed.xml"
    assert found.title and 1 <= len(found.latest) <= 3


def test_a_feeds_own_address_is_taken_as_it_is_and_a_shorthand_is_expanded():
    web = Web()
    web.add("example.substack.com", "/feed", feed(fixture("substack.xml")))
    with web.client() as client:
        assert discover("substack:example", client, resolver).url == "https://example.substack.com/feed"


def test_a_page_naming_no_feed_is_tried_at_the_usual_places():
    web = Web()
    web.add("www.example.com", "/", _page(b"<html><head><title>x</title></head><body>hi</body></html>"))
    web.add("www.example.com", "/atom.xml", feed(fixture("atom.xml"), **{"content-type": "application/atom+xml"}))
    with web.client() as client:
        assert discover("https://www.example.com/", client, resolver).url == "https://www.example.com/atom.xml"


@pytest.mark.parametrize("address", ["https://inside.example.org/", "javascript:alert(1)", "https://www.example.com/"])
def test_no_feed_an_inside_address_or_no_web_address_is_said_so(address):
    web = Web()
    web.add("www.example.com", "/", _page(b"<html>no feed here</html>"))
    with web.client() as client, pytest.raises(NoFeed):
        discover(address, client, resolver)
    assert all(r.url.host != "10.0.0.5" for r in web.seen)  # never asked
