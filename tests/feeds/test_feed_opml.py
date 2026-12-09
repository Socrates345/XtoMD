import pytest

from xmd.feeds.opml import opml_lines

OPML = b"""<?xml version="1.0"?>
<opml version="2.0"><head><title>subs</title></head><body>
  <outline text="Loose" xmlUrl="https://loose.example.org/feed"/>
  <outline text="Econ" title="Econ">
    <outline text="Example | Econ // x" xmlUrl="https://example.substack.com/feed"/>
    <outline text="Bad" xmlUrl="javascript:alert(1)"/>
    <outline text="Known" xmlUrl="https://known.example.org/feed"/>
  </outline>
</body></opml>"""


def test_folders_become_groups_titles_become_safe_names_and_known_feeds_are_left_out():
    assert opml_lines(OPML, {"https://known.example.org/feed"}) == [
        "https://loose.example.org/feed | name:Loose",
        "", "## econ", "https://example.substack.com/feed | name:Example Econ x",
    ]


@pytest.mark.parametrize("data", [
    b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><opml><body/></opml>',
    b'<?xml version="1.0"?><!DOCTYPE x SYSTEM "file:///etc/passwd"><opml><body/></opml>',
    b"<opml><head/></opml>",
])
def test_a_dtd_an_entity_or_no_body_is_refused(data):
    with pytest.raises(ValueError):
        opml_lines(data)
