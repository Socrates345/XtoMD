import json
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from xmd.summary.brief import (
    PICTURE_LINES, Cuts, brief_length, brief_stamp, build_brief, digest_item_ids, load_item_ids, load_run, measure,
    size_line, window_kind,
)
from xmd.summary.brief import MAX_PICTURES, picture_cost
from xmd.summary.chunk import MAX_THEME_IDS, parse_export
from xmd.digest.export import build_export
from xmd.core.models import FeedItem, FetchReport
from xmd.summary.topics import Topic

NOW = datetime(2026, 9, 19, 16, 0, tzinfo=timezone.utc)
PRIORITY = frozenset({"@vip"})
RECAP = frozenset({"chat"})
LEVELS = {"business": "high", "news": "low"}


def _post(n, source, text, group="", images=None, **kw) -> FeedItem:
    return FeedItem(
        source=source, source_type="x", title=text[:60], url=f"https://x.com/{source.lstrip('@')}/status/{n}",
        published=datetime(2026, 9, 19, 6, n, tzinfo=timezone.utc), full_text=text, group=group,
        images=images or [], **kw,
    )


ITEMS = [
    _post(1, "@vip", "priority post text", group="finance"),
    _post(2, "@pic", "an image tweet", group="business", images=["https://img.example/2.jpg"]),
    _post(3, "@b1", "Acme revenue hit $4.2 billion", group="business"),
    _post(4, "@b2", "Acme revenue up 35% on the year", group="business"),
    _post(5, "@n1", "the council voted today", group="news"),
    _post(6, "@u1", "an ungrouped regular post"),
    _post(7, "@r1", "", group="business", retweet_of_author="orig", retweet_of_text="worth amplifying"),
    _post(8, "@c1", "chatter one", group="chat"),
    _post(9, "@c2", "chatter two", group="chat"),
    _post(10, "@s1", "a new paint set was released", group="arts & crafts"),
]
EXPORT_TEXT, MAPPING = build_export(ITEMS, NOW, priority_sources=PRIORITY, recap_groups=RECAP)
NUM = {m["url"]: int(n) for n, m in MAPPING.items()}


def N(post: int) -> int:
    """The export's number for the post created as `post` above."""
    return NUM[next(i.url for i in ITEMS if i.url.endswith(f"/{post}"))]


def _record(chunk, tier, posts, items, ok=True):
    return {"chunk": chunk, "tier": tier, "level": "normal", "ids": [N(p) for p in posts], "ok": ok,
            "reply": {"items": items} if ok else None}


def _item(headline, detail, *posts):
    return {"headline": headline, "detail": detail, "ids": [N(p) for p in posts]}


RECORDS = [
    _record("regular-high-01", "regular", [3, 4], [_item("Acme revenue jumps", "It hit $4.2 billion, up 35%", 3, 4)]),
    _record("regular-02", "regular", [5, 6, 10], [
        _item("Council votes", "The council voted on 63 motions", 5),
        _item("Ungrouped news", "An ordinary post", 6),
        _item("Invented", "cites a post that is in another chunk", 3),
        _item("A paint set ships", "A new paint set was released", 10),
    ]),
    _record("retweets-01", "retweet", [7], [_item("Worth amplifying", "Accounts pushed it", 7)]),
    _record("recap-01", "recap", [8, 9], [_item("Chatter about chatter", "Both accounts posted", 8, 9)]),
]


def _brief(records=RECORDS, repeated=(), **kw):
    return build_brief(
        ITEMS, NOW, records, MAPPING, list(repeated), priority_sources=PRIORITY, recap_groups=RECAP,
        levels=LEVELS, full_name="full.md", model_line="test model", **kw,
    )


def _headings(markdown):
    return [line for line in markdown.splitlines() if line.startswith("## ")]


def test_priority_tweets_come_first_and_in_full_and_appear_once():
    md = _brief().markdown
    assert md.index("## ★ Priority") < md.index("## X / business")
    assert md.count("priority post text") == 1


def test_a_priority_tweet_is_shown_whole_but_its_text_cannot_inject_markup():
    """The ★ Priority section is the one place the brief writes a tweet's own words as markdown, and a priority
    source's quote-tweet carries the words of a stranger: neither may bring an image, a link, a tag or an embed."""
    hostile = _post(
        1, "@vip", "look ![](https://tracker.example/p.gif) [x](https://phish.example) <img src=https://t.example/x.png>",
        retweet_of_author="mal_lory", retweet_of_text="![](https://tracker.example/q.gif) [[a private note]]",
    )
    lines = build_brief([hostile], NOW, [], {}, [], priority_sources=PRIORITY).markdown.splitlines()
    body = next(ln for ln in lines if "p.gif" in ln)
    quoted = next(ln for ln in lines if ln.startswith("🔁 Retweeted"))
    assert "![](" not in body and "<img" not in body
    assert re.search(r"(?<!\\)[\[\]]", body) is None  # no unescaped bracket: no link and no image
    assert "!\\[\\](https://tracker.example/p.gif)" in body
    assert quoted.startswith("🔁 Retweeted @mal\\_lory: !\\[\\](https://tracker.example/q.gif)")
    assert "[[" not in quoted


def test_sections_follow_the_importance_of_their_group_and_the_recap_group_comes_last():
    assert _headings(_brief().markdown) == [
        "## ★ Priority", "## X / business", "## X", "## X / arts and crafts", "## X / news", "## X / chat",
    ]  # high, then normal (ungrouped before groups), then low, then recap


def test_a_bullet_links_to_the_posts_it_cites_by_source():
    md = _brief().markdown
    line = next(l for l in md.splitlines() if "Acme revenue jumps" in l)
    assert "[@b1](https://x.com/b1/status/3)" in line and "[@b2](https://x.com/b2/status/4)" in line
    assert line.startswith("- **Acme revenue jumps** — It hit $4.2 billion, up 35% (")


def test_an_item_that_cites_nothing_of_its_own_chunk_is_dropped_and_counted():
    brief = _brief()
    assert "Invented" not in brief.markdown and brief.stats["dropped_items"] == 1
    assert "1 summary item dropped: no cited post was in its chunk" in brief.markdown


def test_a_looping_reply_keeps_each_story_once():
    """A reply that ran out of stories and looped: the same story reworded (same posts), then whole items copied."""
    looped = [_item("Council votes", "The council voted", 5), _item("Paint set ships", "A paint set was released", 10),
              _item("Council decision taken", "A vote was held", 5)]
    looped += [_item("Paint set ships", "A paint set was released", 10), _item("Council votes", "The council voted", 5)] * 3
    brief = _brief([_record("regular-02", "regular", [5, 6, 10], looped)])
    summary = [l for l in brief.markdown.splitlines() if l.startswith("- **") and not l.startswith("- **@")]
    assert sorted(l.split("**")[1] for l in summary) == ["Council votes", "Paint set ships"]
    assert brief.stats["repeated_items"] == 7 and brief.stats["summary_items"] == 2
    assert "7 summary items dropped: the model repeated an earlier item" in brief.markdown


def test_two_stories_from_one_post_both_stay_when_the_reply_is_not_looping():
    two = [_item("Council votes", "The council voted", 5), _item("Budget passes", "The budget passed too", 5)]
    brief = _brief([_record("regular-02", "regular", [5, 6, 10], two)])
    assert brief.stats["repeated_items"] == 0 and brief.stats["summary_items"] == 2
    assert "repeated an earlier item" not in brief.markdown


def test_a_figure_in_none_of_the_cited_posts_is_not_marked():
    md = _brief().markdown
    assert "⚠" not in next(l for l in md.splitlines() if "Council votes" in l)
    assert "marked ⚠" not in md


def test_two_posts_of_one_repeated_story_make_a_bullet_trending():
    assert "🔥 **Acme revenue jumps**" in _brief(repeated=[(N(3), N(4))]).markdown
    assert "🔥 **" not in _brief().markdown  # no repeated story given, so nothing is trending


def test_a_chunk_that_failed_falls_back_to_one_liners_and_says_so():
    records = [r if r["chunk"] != "regular-02" else _record("regular-02", "regular", [5, 6, 10], [], ok=False)
               for r in RECORDS]
    brief = _brief(records)
    assert "### Not summarized — 1 post" in brief.markdown  # one per section: news, ungrouped, arts and crafts
    assert brief.markdown.count("### Not summarized") == 3
    assert "the council voted today" in brief.markdown and "Council votes" not in brief.markdown
    assert brief.stats["posts_without_summary"] == 3
    assert "3 posts without a summary (chunk failed or not run)" in brief.markdown


def test_a_post_whose_chunk_was_never_run_is_treated_like_a_failure():
    partial = [r for r in RECORDS if r["chunk"] != "retweets-01"]
    assert "### Not summarized" in _brief(partial).markdown


def test_the_recap_group_is_only_a_picture_with_its_themes():
    md = _brief().markdown
    recap = md[md.index("## X / chat"):]
    assert "Recap group: 2 items from 2 sources, 1 theme linking 2 of them.* [full digest](full.md)" in recap  # a short link, not a file name
    assert "**Chatter about chatter**" in recap and "chatter one" not in recap  # the posts themselves stay out


def test_a_recap_groups_image_tweets_are_shown_whole_above_its_themes_and_never_sent_to_the_model():
    items = ITEMS + [_post(11, "@c3", "a chart of the chatter", group="chat", images=["https://img.example/11.jpg"])]
    text, mapping = build_export(items, NOW, priority_sources=PRIORITY, recap_groups=RECAP)
    assert "a chart of the chatter" not in text and len(mapping) == len(MAPPING)
    md = build_brief(items, NOW, RECORDS, MAPPING, [], priority_sources=PRIORITY, recap_groups=RECAP,
                     levels=LEVELS).markdown
    recap = md[md.index("## X / chat"):]
    assert recap.index("### 🖼 Images — 1") < recap.index("![](https://img.example/11.jpg)") < recap.index("### Recap")
    assert "a chart of the chatter" in recap
    assert "Recap group: 2 items from 2 sources" in recap  # the image tweet is not one of the collapsed posts


def test_a_story_of_a_recap_groups_posts_and_its_image_tweets_stays_in_the_group():
    story = "the moderators announced a brand new weekly community challenge for everyone tonight"
    chat = [_post(1, "@c1", story, group="chat"), _post(2, "@c2", story + " soon", group="chat", images=["https://img.example/2.jpg"]),
            _post(3, "@c3", story + " details", group="chat", images=["https://img.example/3.jpg"])]
    md = build_brief(chat, NOW, [], {}, [], recap_groups=RECAP).markdown
    assert "## Trending" not in md and "**Repeated in this group — 1**" in md
    alone = build_brief(chat[1:], NOW, [], {}, [], recap_groups=RECAP).markdown  # nothing left to collapse
    assert "## Trending" not in alone and "**Repeated in this group — 1**" in alone and "Recap group:" not in alone


def test_a_recap_theme_links_a_few_of_its_posts_with_a_sources_posts_together():
    """The reader picks a theme to open its posts: a few links, a source's together, and the rest counted (a run
    made before the cap, or a server that ignored the schema, can cite more)."""
    chat = [_post(20 + k, "@c1" if k < 6 else "@c2", f"chatter {k}", group="chat") for k in range(8)]
    text, mapping = build_export(chat, NOW, recap_groups=RECAP)
    posts, _ = parse_export(text, mapping)
    ids = [p.n for p in posts]
    cited = [ids[0], ids[1], ids[6], *ids[2:6]]  # @c1 twice, @c2, @c1 again; the model left the last post out
    theme = {"headline": "Chatter", "detail": "Everyone posted", "ids": cited}
    records = [{"chunk": "recap-01", "tier": "recap", "level": "normal", "ids": ids, "ok": True, "reply": {"items": [theme]}}]
    md = build_brief(chat, NOW, records, mapping, [], recap_groups=RECAP).markdown
    line = next(l for l in md.splitlines() if l.startswith("- **Chatter**"))
    assert line.count("](https://x.com/") == MAX_THEME_IDS and line.endswith(f" +{len(cited) - MAX_THEME_IDS})")
    assert "[@c1](https://x.com/c1/status/20) [2](https://x.com/c1/status/21) [3](https://x.com/c1/status/22)" in line
    assert " · [@c2](https://x.com/c2/status/26)" in line  # after the first source's, though cited between them
    assert f"Recap group: 8 items from 2 sources, 1 theme linking {MAX_THEME_IDS} of them.*" in md  # the links shown


def test_image_tweets_are_kept_whole_in_their_own_section_and_counted():
    brief = _brief()
    section = brief.markdown[brief.markdown.index("## X / business"):brief.markdown.index("## X\n")]
    assert "an image tweet" in section and "![](https://img.example/2.jpg)" in section
    assert brief.stats["images"] == 1


def test_retweet_themes_sit_in_the_section_of_their_posts():
    md = _brief().markdown
    section = md[md.index("## X / business"):md.index("## X\n")]
    assert "### 🔁 Retweets — 1 theme" in section and "**Worth amplifying**" in section


def test_no_folds_and_no_ampersand_in_any_heading_because_obsidian_cannot_use_either():
    md = _brief().markdown
    assert "<details" not in md
    assert all("&" not in line for line in md.splitlines() if line.startswith("#"))
    assert "## X / arts and crafts" in md


def test_the_contents_link_every_section():
    md = _brief().markdown
    assert "- [★ Priority](#%E2%98%85%20Priority) — 1 tweet" in md
    assert "- [X / business](#X%20/%20business) — 3 entries" in md  # the image tweet, a bullet and a theme


def test_the_header_is_the_date_the_size_and_the_full_digest_and_nothing_else():
    brief = _brief()
    lines = brief.markdown.splitlines()
    assert lines[0] == "# X brief — 2026-09-19"  # only the date: no time of day, no model
    assert lines[2] == f"**{brief.stats['lines']} lines · 1 picture** · [full digest](full.md)"  # tiny: not rounded
    for gone in ("items ·", "sources", "quick digest", "Brief by", "compression", "min read", "priority · "):
        assert gone not in "\n".join(lines[:6])


def test_a_size_is_lines_rounded_to_ten_from_a_hundred_on_and_the_pictures_when_there_are_any():
    assert size_line(904, 231) == "~900 lines · 231 pictures"
    assert size_line(1, 1) == "1 line · 1 picture" and size_line(99, 0) == "99 lines" and size_line(105, 2) == "~100 lines · 2 pictures"


def test_the_length_a_share_is_taken_of_is_the_lines_plus_a_weight_per_picture_and_the_stats_keep_the_detail():
    brief = _brief()
    header = brief.markdown.splitlines()[2]
    words, images = measure(brief.markdown)
    assert brief.stats["words"] == words - measure(header)[0] and brief.stats["images"] == images == 1  # not counting the header itself
    assert brief.stats["length"] == round(brief.stats["lines"] + PICTURE_LINES, 1)
    assert brief_length(400, 0) == 400 and round(brief_length(0, 15)) == 40  # 15 pictures weigh 40 lines (4 s each at 40 a minute)
    assert set(brief.stats["bands"]) >= {"priority", "images", "summary", "retweet themes", "recap"}
    assert sum(brief.stats["band_lengths"].values()) <= brief.stats["length"]


def test_a_tweet_shown_on_several_lines_counts_every_line_the_reader_meets():
    tweet = _post(59, "@vip", "my own comment", group="business", retweet_of_author="orig", retweet_of_text="the post quoted")
    _text, mapping = build_export([tweet], NOW, priority_sources=PRIORITY, recap_groups=RECAP)
    brief = build_brief([tweet], NOW, [], mapping, [], priority_sources=PRIORITY, recap_groups=RECAP)
    written = [line for line in brief.markdown.splitlines() if line.strip()]
    assert "my own comment" in written and any("the post quoted" in line for line in written)  # a line each
    assert brief.stats["lines"] == len(written) - 1  # all but the size line, filled in after the count


def test_the_model_that_wrote_the_brief_is_only_an_invisible_comment_at_the_end():
    md = _brief().markdown
    assert md.rstrip().endswith("<!-- test model -->")  # provenance for debugging, invisible when reading
    assert "test model" not in md.replace("<!-- test model -->", "")
    assert measure(md)[0] == measure(md.replace("<!-- test model -->", ""))[0]  # and it costs the reader nothing


def test_a_bigger_brief_reports_more_lines_and_pictures():
    tweets = [_post(10 + k % 49, f"@i{k}", f"picture tweet {k}", group="business", images=[f"https://img.example/{k}.jpg"])
              for k in range(90)]
    items = ITEMS + tweets
    _text, mapping = build_export(items, NOW, priority_sources=PRIORITY, recap_groups=RECAP)
    brief = build_brief(items, NOW, [], mapping, [], priority_sources=PRIORITY, recap_groups=RECAP, full_name="full.md")
    header = brief.markdown.splitlines()[2]
    assert brief.stats["lines"] >= 180 and brief.stats["images"] == 91  # a picture and a caption each, and the first brief's
    assert header == f"**{size_line(brief.stats['lines'], 91)}** · [full digest](full.md)" and "91 pictures" in header


def test_a_digests_items_are_read_from_its_item_ids_in_both_markdown_and_html_forms():
    text = ("#### @a <!-- item:aaaa1111aaaa1111 --> [Post Link](u)\n\n<h4>@b <!-- item:bbbb2222bbbb2222 --> <a>x</a></h4>\n"
            "#### @a <!-- item:aaaa1111aaaa1111 --> again\n")
    assert digest_item_ids(text) == ["aaaa1111aaaa1111", "bbbb2222bbbb2222"]  # in order, once each
    assert digest_item_ids("no items here") == []


def test_a_digests_item_ids_come_from_its_items_file_or_else_from_its_full_digest(tmp_path):
    export = tmp_path / ".export" / "2026-09-20-1156.txt"
    full = tmp_path / "2026-09-20-1156.md"
    assert load_item_ids(export, full) is None  # neither is there

    full.write_text("#### @a <!-- item:aaaa1111aaaa1111 --> [Post Link](u)\n", encoding="utf-8")
    assert load_item_ids(export, full) == ["aaaa1111aaaa1111"]  # a digest from before the items file existed

    export.parent.mkdir()
    ids = ["bbbb2222bbbb2222", "cccc3333cccc3333"]
    export.with_suffix(".items.json").write_text(json.dumps(ids), encoding="utf-8")
    assert load_item_ids(export, full) == ids  # the items file wins over the full digest...
    full.unlink()
    assert load_item_ids(export, full) == ids  # ...and the full digest is not needed


def test_the_brief_links_no_full_digest_when_there_is_none():
    md = build_brief(
        ITEMS, NOW, RECORDS, MAPPING, [], priority_sources=PRIORITY, recap_groups=RECAP,
        levels=LEVELS, full_name="", model_line="test model",
    ).markdown
    assert md.splitlines()[2].startswith("**") and md.splitlines()[2].endswith(" picture**")  # no `· [full digest]`
    assert "full digest" not in md  # not in the recap note either


def test_window_kind_reads_the_labelled_export_header_or_says_neither():
    assert window_kind("# X to MD export — 2026-09-22 21:04 (past 24h)\n...") == "24h"
    assert window_kind("# X to MD export — 2026-09-22 06:00 (since last run)\n...") == "lastrun"
    assert window_kind("# X to MD export — 2026-09-22 06:00\n...") == ""


def test_brief_stamp_is_date_hour_ampm_and_window_kind():
    utc = timezone.utc
    assert brief_stamp(datetime(2026, 9, 22, 21, 4, tzinfo=utc), "24h", utc) == "2026-09-22-9pm-24h"
    assert brief_stamp(datetime(2026, 9, 22, 6, 0, tzinfo=utc), "lastrun", utc) == "2026-09-22-6am-lastrun"
    assert brief_stamp(datetime(2026, 9, 22, 0, 0, tzinfo=utc), "24h", utc) == "2026-09-22-12am-24h"
    assert brief_stamp(datetime(2026, 9, 22, 12, 0, tzinfo=utc), "24h", utc) == "2026-09-22-12pm-24h"
    assert brief_stamp(datetime(2026, 9, 22, 6, 0, tzinfo=utc), "", utc) == "2026-09-22-6am"


def test_brief_stamp_reads_the_hour_and_date_on_the_configured_clock():
    paris = ZoneInfo("Europe/Paris")
    assert brief_stamp(datetime(2026, 9, 28, 16, 0, tzinfo=timezone.utc), "lastrun", paris) == "2026-09-28-6pm-lastrun"
    assert brief_stamp(datetime(2026, 12, 28, 16, 0, tzinfo=timezone.utc), "24h", paris) == "2026-12-28-5pm-24h"  # winter: UTC+1
    assert brief_stamp(datetime(2026, 9, 28, 22, 30, tzinfo=timezone.utc), "24h", paris) == "2026-09-29-12am-24h"  # next day


def test_measure_counts_link_text_and_images_but_not_urls_or_markup():
    assert measure("![](http://i/1.jpg) [text](https://u/1) https://u/2 word **bold** <!-- x --> <a id=\"y\"></a>") == (3, 1)


def test_a_saved_run_is_loaded_with_its_records_in_run_order(tmp_path):
    (tmp_path / "recap-01.json").write_text(json.dumps({"chunk": "recap-01", "ok": True}), encoding="utf-8")
    (tmp_path / "regular-01.json").write_text(json.dumps({"chunk": "regular-01", "ok": False}), encoding="utf-8")
    (tmp_path / "run.json").write_text(
        json.dumps({"label": "t", "chunks": [{"chunk": "regular-01"}, {"chunk": "recap-01"}]}), encoding="utf-8")
    manifest, records = load_run(tmp_path)
    assert manifest["label"] == "t" and [r["chunk"] for r in records] == ["regular-01", "recap-01"]


@pytest.mark.parametrize("levels", [{}, {"business": "low", "news": "high"}])
def test_the_order_of_sections_follows_whatever_levels_the_run_used(levels):
    md = build_brief(ITEMS, NOW, RECORDS, MAPPING, [], priority_sources=PRIORITY, recap_groups=RECAP,
                     levels=levels).markdown
    headings = _headings(md)
    assert headings[0] == "## ★ Priority" and headings[-1] == "## X / chat"
    if levels:
        assert headings.index("## X / news") < headings.index("## X") < headings.index("## X / business")


def _images_band(images_per_tweet):
    """The lines of the Images band for image tweets with the given numbers of pictures (and nothing else)."""
    items = [_post(20 + k, f"@p{k}", f"caption number {k}", group="business",
                   images=[f"https://img.example/{k}-{j}.jpg" for j in range(n)]) for k, n in enumerate(images_per_tweet)]
    _text, mapping = build_export(items, NOW, priority_sources=PRIORITY, recap_groups=RECAP)
    md = build_brief(items, NOW, [], mapping, [], priority_sources=PRIORITY, recap_groups=RECAP, levels=LEVELS).markdown
    lines = md.splitlines()
    start = next(k for k, line in enumerate(lines) if line.startswith("### 🖼 Images"))
    stop = next((k for k in range(start + 1, len(lines)) if lines[k].startswith(("### ", "---", "<a id="))), len(lines))
    return lines[start:stop]


def test_the_caption_comes_below_its_picture_and_every_picture_is_followed_by_a_blank_line():
    lines = _images_band([2])
    first, second = (k for k, line in enumerate(lines) if line.startswith("![]("))
    caption = next(k for k, line in enumerate(lines) if "caption number 0" in line)
    assert second == first + 2 and lines[first + 1] == ""  # a blank line between the two pictures of one tweet
    assert caption == second + 2 and lines[second + 1] == ""  # the caption comes after both, past a blank line
    assert not lines[caption].startswith("- ") and "[↗](https://x.com/p0/status/20)" in lines[caption]  # a caption, with its link


def test_consecutive_image_tweets_are_separated_by_a_blank_line_and_pictures_are_never_adjacent():
    lines = _images_band([1, 1])
    pictures = [k for k, line in enumerate(lines) if line.startswith("![](")]
    captions = [k for k, line in enumerate(lines) if "caption number" in line]
    assert len(pictures) == 2 and len(captions) == 2
    assert pictures[0] < captions[0] < pictures[1] < captions[1]  # picture, its caption, then the next tweet's picture
    assert lines[captions[0] + 1] == ""  # a blank line between the tweets
    assert all(not (lines[k].startswith("![](") and lines[k + 1].startswith("![](")) for k in range(len(lines) - 1))


def test_a_sections_summary_and_louder_names_open_it_as_quotes_above_its_bullets():
    topics = {"X / business": [Topic("ACME", 25, 3, 7.3)]}
    brief = _brief(topics=topics, summaries={"X / business": "ACME dominated, posted about by 3 accounts."})
    section = brief.markdown[brief.markdown.index("## X / business"):brief.markdown.index("## X\n")]
    lead = section.split("### ")[0]
    assert "> **In short:** ACME dominated, posted about by 3 accounts." in lead
    assert "> 🔥 **Louder than usual:** **ACME** (25 posts from 3 accounts, usually ~7)" in lead
    assert lead.index("In short") < lead.index("Louder") and ">\n" in lead  # two quoted paragraphs
    assert brief.stats["section_summaries"] == 1 and brief.stats["louder_topics"] == 1
    assert "section summary" in brief.stats["bands"]


def test_a_section_without_a_summary_or_topics_has_no_lead_and_the_priority_section_never_has_one():
    md = _brief(topics={"X / news": [Topic("Foo", 7, 3, 1.0)]}).markdown
    assert "In short" not in md and md.count("Louder than usual") == 1
    assert "Louder than usual" not in md[md.index("## ★ Priority"):md.index("## X / business")]


def test_a_priority_tweet_shows_its_pictures_first_with_a_blank_line_after_each_and_its_text_below():
    tweet = _post(30, "@vip", "the priority caption", group="finance", images=["https://img.example/a.jpg", "https://img.example/b.jpg"])
    items = [tweet]
    _text, mapping = build_export(items, NOW, priority_sources=PRIORITY, recap_groups=RECAP)
    md = build_brief(items, NOW, [], mapping, [], priority_sources=PRIORITY, recap_groups=RECAP).markdown
    lines = md.splitlines()
    heading = next(k for k, line in enumerate(lines) if line.startswith("#### @vip"))
    assert lines[heading + 2] == "![](https://img.example/a.jpg)" and lines[heading + 3] == ""
    assert lines[heading + 4] == "![](https://img.example/b.jpg)" and lines[heading + 5] == ""
    assert lines[heading + 6] == "the priority caption"  # the text is the caption, below both pictures


RETWEETED = "The central bank will cut rates by half a point next week, people familiar say"
VIPS = frozenset({"@vip", "@vip2", "@vip3"})
SHARED = [
    _post(40, "@vip", "my own words", group="finance"),
    _post(41, "@vip2", "", retweet_of_author="desk", retweet_of_text=RETWEETED, images=["https://img.example/r.jpg"]),
    _post(42, "@vip3", "Huge if true", retweet_of_author="desk", retweet_of_text=RETWEETED),
]


def test_a_post_several_priority_tweets_retweet_comes_first_in_the_brief_once_with_their_comments():
    md = build_brief(SHARED, NOW, [], {}, [], priority_sources=VIPS).markdown
    priority = md.split("## ★ Priority\n\n", 1)[1].split("## Trending", 1)[0]
    assert priority.startswith("#### 🔁 @desk — retweeted 2 times\n\n![](https://img.example/r.jpg)\n\n"
                               f"{RETWEETED}\n\n- **@vip3** <!-- item:")  # pictures first, as for any priority tweet
    assert priority.count(RETWEETED[:40]) == 1
    assert "Huge if true [↗](https://x.com/vip3/status/42)" in priority
    assert "- 🔁 without a comment: [@vip2](https://x.com/vip2/status/41)" in priority
    assert priority.index("- 🔁 without a comment") < priority.index("#### @vip <!-- item:")


def test_cut_to_one_liners_a_retweeted_post_is_one_line_with_its_comments_indented_under_it():
    md = build_brief(SHARED, NOW, [], {}, [], priority_sources=VIPS, cuts=Cuts(priority_one_liners=True)).markdown
    lines = md.split("## ★ Priority\n\n", 1)[1].splitlines()[2:6]
    assert lines[0] == f"- 🔁 **@desk** — retweeted 2 times · {RETWEETED}"
    assert lines[1].startswith("  - **@vip3** <!-- item:") and lines[1].endswith("Huge if true [↗](https://x.com/vip3/status/42)")
    assert lines[2] == f"  - 🔁 without a comment: [@vip2](https://x.com/vip2/status/41) <!-- item:{SHARED[1].id} -->"
    assert lines[3].startswith("- **@vip** · ") and "![](" not in md.split("## Trending", 1)[0]


def test_a_priority_tweet_heading_escapes_underscores_in_the_handle():
    tweet = _post(31, "@v_ip_", "text", group="finance")
    md = build_brief([tweet], NOW, [], {}, [], priority_sources=frozenset({"@v_ip_"})).markdown
    assert f"#### @v\\_ip\\_ <!-- item:{tweet.id} --> [Post Link](https://x.com/v_ip_/status/31)" in md


def test_a_brief_whose_fetch_had_trouble_says_so_in_its_first_line_and_ends_with_the_report():
    """On a timer the brief is all its reader sees of the run: an account that could not be fetched must not be
    something only the log knows."""
    report = FetchReport(NOW, 9, failed=(("@bob", "Server error '520 <none>'"),))
    md = _brief(fetch_report=report).markdown

    top = md.splitlines()[2]
    assert " lines · " in top and top.endswith("⚠ [1 source not fetched](#Fetch%20report)")
    assert _headings(md)[-1] == "## Fetch report"
    assert "- @bob: Server error '520 &lt;none&gt;'" in md and "<none>" not in md


def test_a_brief_whose_fetch_went_well_says_nothing_about_it():
    assert "Fetch report" not in _brief().markdown
    assert _brief(fetch_report=FetchReport(NOW, 9)).markdown == _brief().markdown


def _gallery(n):
    return [f"https://img.example/g{k}.jpg" for k in range(n)]


@pytest.mark.parametrize("priority", [True, False])
def test_a_post_with_more_than_max_pictures_shows_none_but_counts_them_with_its_link(priority):
    post = _post(2, "@vip" if priority else "@pic", "a big gallery", group="business", images=_gallery(MAX_PICTURES + 1))
    _, mapping = build_export([post], NOW, priority_sources=PRIORITY)
    brief = build_brief([post], NOW, [], mapping, [], priority_sources=PRIORITY)
    assert "![](" not in brief.markdown and brief.stats["images"] == 0
    assert f"🖼 {MAX_PICTURES + 1} pictures: [Post Link]({post.url})" in brief.markdown
    assert "a big gallery" in brief.markdown


def test_a_post_with_max_pictures_shows_them_all():
    post = _post(2, "@pic", "four of them", group="business", images=_gallery(MAX_PICTURES))
    _, mapping = build_export([post], NOW)
    brief = build_brief([post], NOW, [], mapping, [])
    assert brief.markdown.count("![](") == MAX_PICTURES and "pictures:" not in brief.markdown


def test_picture_cost_matches_what_is_shown():
    assert picture_cost(MAX_PICTURES) == (MAX_PICTURES, MAX_PICTURES)
    assert picture_cost(MAX_PICTURES + 3) == (1, 0)


def test_the_feeds_block_opens_the_brief_under_its_size_line_and_counts_for_nothing_in_it():
    plain = _brief()
    top = ["## 📰 New to read — 1", "", "- [A post](https://blog.example.org/a) — Example Blog"]
    with_top = _brief(top=top)
    assert with_top.stats == plain.stats  # the size line, --keep and every cut measure the X part alone
    lines = with_top.markdown.splitlines()
    assert lines[0].startswith("# Daily brief — ") and plain.markdown.startswith("# X brief — ")
    assert lines[2] == plain.markdown.splitlines()[2]
    assert lines[4:8] == top + [""]
    assert with_top.markdown.replace("\n".join(top) + "\n\n", "").replace("Daily brief", "X brief") == plain.markdown
    assert _brief(top=[]).markdown.replace("Daily brief", "X brief") == plain.markdown
