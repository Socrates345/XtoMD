import threading

import httpx
import pytest
from helpers import Web, feed, fixture, gzipped, resolver

from xmd.feeds import fetch
from xmd.feeds.fetch import USER_AGENT, fetch_many, fetch_one
from xmd.feeds.net import is_public


def _one(web: Web, url: str, **kwargs):
    with web.client() as client:
        return fetch_one(client, url, resolver=resolver, **kwargs)


def test_a_feed_is_fetched_from_the_checked_address_with_an_honest_user_agent_and_tls_on_the_name():
    web = Web()
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml"), etag='"v1"', **{"last-modified": "Wed, 09 Dec 2026 08:00:00 GMT"}))
    got = _one(web, "https://blog.example.org/feed")
    assert got.status == "ok" and got.body == fixture("rss2.xml") and got.etag == '"v1"'
    request = web.seen[0]
    assert request.url.host == "93.184.216.34" and request.headers["host"] == "blog.example.org"
    assert request.extensions["sni_hostname"] == "blog.example.org"
    assert request.headers["user-agent"] == USER_AGENT and "Mozilla" not in USER_AGENT


def test_an_unchanged_feed_costs_a_304_and_keeps_its_validators():
    web = Web()
    web.add("blog.example.org", "/feed", lambda r: httpx.Response(
        304 if r.headers.get("if-none-match") == '"v1"' and r.headers.get("if-modified-since") else 200))
    got = _one(web, "https://blog.example.org/feed", etag='"v1"', last_modified="Wed, 09 Dec 2026 08:00:00 GMT")
    assert got.status == "not-modified" and got.etag == '"v1"' and got.body == b""


@pytest.mark.parametrize("url, words", [
    ("https://inside.example.org/feed", "blocked address"),
    ("https://metadata.example.org/latest/meta-data/", "blocked address"),
    ("https://mixed.example.org/feed", "blocked address"),
    ("http://127.0.0.1/feed", "blocked address"),
    ("http://[::ffff:10.0.0.1]/feed", "blocked address"),
    ("https://unknown.example.org/feed", "could not connect"),
])
def test_only_public_addresses_are_ever_asked(url, words):
    web = Web()
    got = _one(web, url)
    assert got.status == "error" and got.error == words and web.seen == []


def test_a_redirect_into_the_private_network_is_refused_at_that_hop():
    web = Web()
    web.add("blog.example.org", "/feed", httpx.Response(302, headers={"location": "https://inside.example.org/x"}))
    got = _one(web, "https://blog.example.org/feed")
    assert got.error == "blocked address" and len(web.seen) == 1


def test_permanent_redirects_say_where_the_feed_moved_and_a_temporary_one_does_not():
    web = Web()
    web.add("blog.example.org", "/old", httpx.Response(301, headers={"location": "https://moved.example.org/feed"}))
    web.add("blog.example.org", "/temp", httpx.Response(302, headers={"location": "/feed"}))
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml")))
    web.add("moved.example.org", "/feed", feed(fixture("rss2.xml")))
    moved = _one(web, "https://blog.example.org/old")
    assert moved.status == "ok" and moved.moved_to == "https://moved.example.org/feed"
    temp = _one(web, "https://blog.example.org/temp")
    assert temp.status == "ok" and temp.moved_to == "" and temp.final_url == "https://blog.example.org/feed"


def test_a_redirect_loop_or_a_bad_target_ends_in_our_own_words():
    web = Web()
    web.add("blog.example.org", "/loop", httpx.Response(302, headers={"location": "/loop"}))
    web.add("blog.example.org", "/js", httpx.Response(302, headers={"location": "javascript:alert(1)"}))
    assert _one(web, "https://blog.example.org/loop").error == "too many redirects"
    assert _one(web, "https://blog.example.org/js").error == "bad redirect"


def test_a_body_over_the_cap_is_cut_off_even_when_it_arrives_compressed(monkeypatch):
    monkeypatch.setattr(fetch, "MAX_BYTES", 1000)
    web = Web()
    web.add("blog.example.org", "/big", feed(b"x" * 2000))
    web.add("blog.example.org", "/bomb", gzipped(b"<rss>" + b" " * 50_000))
    assert _one(web, "https://blog.example.org/big").error == "too large"
    assert _one(web, "https://blog.example.org/bomb").error == "too large"


def test_errors_are_said_in_our_words_and_retry_after_is_kept():
    web = Web()
    web.add("blog.example.org", "/gone", httpx.Response(404, text="<script>server words</script>"))
    web.add("blog.example.org", "/busy", httpx.Response(429, headers={"retry-after": "3600"}))
    web.add("blog.example.org", "/cf", httpx.Response(403))
    assert _one(web, "https://blog.example.org/gone").error == "HTTP 404"
    busy = _one(web, "https://blog.example.org/busy")
    assert busy.error == "HTTP 429" and busy.retry_after == 3600
    assert _one(web, "https://blog.example.org/cf").error == "blocked (HTTP 403)"


def test_many_feeds_are_fetched_and_a_hung_one_does_not_hold_the_rest(monkeypatch):
    web = Web()
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml")))
    web.add("atom.example.net", "/feed", feed(fixture("atom.xml")))

    def hang(request):
        raise httpx.ReadTimeout("slow", request=request)

    web.add("slow.example.org", "/feed", hang)
    with web.client() as client:
        got = fetch_many([("https://blog.example.org/feed", "", ""), ("https://atom.example.net/feed", "", ""),
                          ("https://slow.example.org/feed", "", "")], client, resolver)
    assert [got[u].status for u in got] == ["ok", "ok", "error"]
    assert got["https://slow.example.org/feed"].error == "timed out"


@pytest.mark.parametrize("ip, public", [
    ("93.184.216.34", True), ("2606:2800:220:1:248:1893:25c8:1946", True), ("10.1.2.3", False),
    ("172.16.0.1", False), ("192.168.1.1", False), ("127.0.0.1", False), ("169.254.169.254", False),
    ("100.64.0.1", False), ("0.0.0.0", False), ("::1", False), ("fc00::1", False), ("fe80::1", False),
    ("::ffff:192.168.0.1", False), ("64:ff9b::a00:1", False), ("2002:a00:1::", False), ("224.0.0.1", False),
])
def test_what_counts_as_public(ip, public):
    assert is_public(ip) is public


def test_then_runs_on_each_fetch_and_its_result_is_kept_instead():
    web = Web()
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml")))
    with web.client() as client:
        got = fetch_many([("https://blog.example.org/feed", "", ""), ("https://slow.example.org/feed", "", "")],
                         client, resolver, then=lambda f: (f.status, len(f.body)))
    assert got == {"https://blog.example.org/feed": ("ok", len(fixture("rss2.xml"))),
                   "https://slow.example.org/feed": ("error", 0)}


def test_past_the_deadline_nothing_more_is_asked():
    web = Web()
    web.add("blog.example.org", "/feed", feed(fixture("rss2.xml")))
    with web.client() as client:
        got = fetch_many([("https://blog.example.org/feed", "", ""), ("https://blog.example.org/feed2", "", "")],
                         client, resolver, run_seconds=0)
    assert [(g.status, g.error) for g in got.values()] == [("not-reached", "")] * 2 and web.seen == []


def test_at_the_deadline_only_a_site_that_kept_us_waiting_has_timed_out(monkeypatch):
    release = threading.Event()
    web = Web()
    web.add("slow.example.org", "/feed", lambda r: (release.wait(10), httpx.Response(404))[1])
    wanted = [("https://slow.example.org/feed", "", ""), ("https://slow.example.org/next", "", "")]
    try:
        with web.client() as client:
            busy = fetch_many(wanted, client, resolver, run_seconds=0.2)
            monkeypatch.setattr(fetch, "TIMEOUT", httpx.Timeout(0.05))
            hung = fetch_many(wanted, client, resolver, run_seconds=0.2)
    finally:
        release.set()
    assert [g.status for g in busy.values()] == ["not-reached", "not-reached"]
    assert [(g.status, g.error) for g in hung.values()] == [("error", "timed out"), ("not-reached", "")]
