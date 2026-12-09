import pytest

from xmd.core.urls import MAX_URL, canonical, md_target, web_link


@pytest.mark.parametrize("url", [
    "javascript:alert(1)", "file:///etc/passwd", "data:text/html,x", "/relative/path", "ftp://a.example/x",
    "https://", "https://a.example/with space", "https://a.example/\x00", "https://a.example:notaport/",
    "https://a.example/" + "x" * MAX_URL, "", "   ",
])
def test_only_plain_web_links_are_kept(url):
    assert web_link(url) is None


def test_a_web_link_is_kept_stripped():
    assert web_link("  https://a.example/p?q=1  ") == "https://a.example/p?q=1"


def test_two_spellings_of_one_link_share_a_canonical_form():
    a = "HTTPS://User:pw@Blog.Example.COM:443/p/post/?utm_source=x&id=3&fbclid=y#comments"
    b = "https://blog.example.com/p/post?id=3"
    assert canonical(a) == canonical(b) == "https://blog.example.com/p/post?id=3"
    assert canonical("http://a.example:8080/") == "http://a.example:8080/"
    assert canonical("https://a.example") == "https://a.example/"


def test_a_link_target_cannot_end_the_link_or_open_markup():
    target = md_target("https://a.example/x_(y)[z]<b>\"`\\")
    assert not set("()[]<>\"`\\") & set(target)
    assert target.startswith("https://a.example/x_%28y%29%5Bz%5D")
