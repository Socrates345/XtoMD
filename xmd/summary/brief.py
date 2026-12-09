"""Assemble a run's replies into the readable brief.

The model wrote summaries of chunks (see runner.py); this turns them into one markdown
file a person reads, in the order of the reader's own ladder: priority tweeters first
and in full (a post several of them retweeted at their top, once, with their comments
under it), then trending stories, then each group's section, the most important
group first and the recap group last. A section holds its image tweets whole, the
model's summary bullets (each linking to the tweets it draws on), and retweet themes.

What the model wrote is never taken on trust:
- cited post numbers that are not in the chunk are dropped, and an item left with no
  real source is dropped with them;
- an item repeating an earlier one of its chunk (the model looping: same headline, or
  in a looping reply the same cited posts) is dropped;
- an item whose numbers, handles or tickers are in none of its cited posts is kept as
  it is, unmarked: extras/run_stats.py counts those;
- a chunk that failed, or was never run, falls back to the quick digest's one-liners
  for its posts, and says so.

Priority and image tweets are rendered by render.py, exactly as in the quick digest:
the model never sees them. Like the quick digest this uses plain headings, lists and
links only, no `<details>` (Obsidian's Live Preview cannot render it).
"""

from __future__ import annotations

import html
import json
import re
import shutil
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path

from .chunk import LEVEL_ORDER, MAX_THEME_IDS
from ..core.config import LANGUAGE_NAMES
from ..core.models import URL, FeedItem, FetchReport
from ..core.store import Store
from ..digest.render import (
    DEFAULT_MEDIA_CHARS, DEFAULT_RETWEET_CHARS, DEFAULT_SNIPPET_CHARS, Retweeted, Translated, _count, _fragment,
    _grouped_chronological, _inline, _line_text, _md, _not_in_original, _original_line, _post_line, _retweet_line,
    _stories, _story_lines, _trending_block, body_md, fetch_note, fetch_report_lines, retweet_comments,
    retweeted_heading, section_key, section_key_for, section_label, sectioned, shared_retweets, words_md,
)
from ..core.tiers import MEDIA, PRIORITY, RECAP, REGULAR, RETWEET, in_recap_group, tier_of
from .topics import Topic
from ..digest.trending import DEFAULT_SIMILARITY, find_stories

# A brief's size is what is in it, not a reading time: the reader skims, so how long a brief takes depends on what
# catches the eye, not on its length (docs/digest-summary.md, "Size", changelog 25). The header says its lines and
# pictures. Cutting it to a share of the whole day (`--keep`, budget.py) weighs it by `brief_length`: its non-blank
# lines, a picture weighing PICTURE_LINES more on top of its own line. That weight is the one the reading times had
# (measured 2026-09-20: 40 lines a minute, 4 s a picture, so a picture is 4 s of lines), so a share of the day
# compares with the minutes it replaces: 10 old minutes are 400.
PICTURE_LINES = 4 * 40 / 60
MAX_PICTURES = 4  # a post with more pictures shows none: one line says how many, with the post's link
MAX_CITES = 4  # links shown per item; the rest are counted (a recap theme has its own cap, chunk.MAX_THEME_IDS)
PRIORITY_LINE_CHARS = 280  # a priority tweet cut to one line (see Cuts) keeps about a tweet's worth

_ITEM_ID = re.compile(r"<!-- item:([0-9a-f]+) -->")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_TAG = re.compile(r"<[^>\n]*>")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")


@dataclass(frozen=True)
class BriefItem:
    """One summary bullet, after checking."""

    tier: str  # of the chunk it came from: regular, retweet or recap
    section: str  # the section label it is filed under
    headline: str
    detail: str
    ids: tuple[int, ...]  # cited posts that really are in its chunk, without repeats
    trending: bool  # two or more of them are the same repeated story


@dataclass
class Brief:
    markdown: str
    stats: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Cuts:
    """What a brief leaves out to fit a share of the whole day (`--keep`, see budget.py). The default cuts nothing."""

    keep: float | None = None  # the share kept, in percent, for the header
    priority_one_liners: bool = False  # priority tweets as one line each, no pictures
    pictures: frozenset[str] | None = None  # image tweets (by item id) shown with their pictures; None: all
    captions: frozenset[str] | None = None  # of the others, those still given a line; the rest are a list of links

    def keeps_pictures(self, item: FeedItem) -> bool:
        return self.pictures is None or item.id in self.pictures

    def keeps_caption(self, item: FeedItem) -> bool:
        return self.captions is None or item.id in self.captions


def measure(text: str) -> tuple[int, int]:
    """(words a reader meets, images) in some of the brief's markdown: link text counts, URLs, tags,
    comments and markup do not. One measure for every system, as the plan asks."""
    images = len(_IMAGE.findall(text))
    text = _COMMENT.sub(" ", _IMAGE.sub(" ", text))
    text = URL.sub(" ", _LINK.sub(r"\1", _TAG.sub(" ", text)))
    return sum(1 for token in text.split() if any(c.isalnum() for c in token)), images


def picture_cost(images: int) -> tuple[int, int]:
    """(lines, pictures) a post's `images` pictures add to the brief as _pictures shows them."""
    return (images, images) if images <= MAX_PICTURES else (1, 0)


def _pictures(images: list[str], url: str = "") -> list[str]:
    """A post's pictures, each followed by a blank line; past MAX_PICTURES, one line counting them instead, with
    the post's link (a gallery that size buries the brief, and is better looked at on X)."""
    if len(images) <= MAX_PICTURES:
        return [line for image in images for line in (f"![]({image})", "")]
    count = f"🖼 {len(images)} pictures"
    return [f"{count}: [Post Link]({url})" if url else count, ""]


def brief_length(lines: int, images: int) -> float:
    """What a brief, or part of one, weighs when it is cut to a share of the day: its non-blank lines, plus
    PICTURE_LINES a picture."""
    return lines + images * PICTURE_LINES


def size_line(lines: int, images: int) -> str:
    """A brief's size as its header tells it: "~900 lines · 231 pictures". Lines are rounded to ten from a hundred
    on, so the figure stays easy to compare from one day to the next; no pictures, no mention of them."""
    shown = f"~{round(lines, -1)}" if lines >= 100 else f"{lines}"
    return f"{shown} {'line' if lines == 1 else 'lines'}" + (f" · {_count(images, 'picture')}" if images else "")


def _content_lines(lines: list[str]) -> int:
    """Non-blank lines as the file will have them: an entry may hold several (a tweet's paragraphs)."""
    return sum(1 for entry in lines for line in entry.split("\n") if line.strip())


def digest_item_ids(markdown: str) -> list[str]:
    """The ids of the items a full digest lists, in order and without repeats: every item's heading carries
    `<!-- item:ID -->`, in markdown and inside the retweet toggle alike."""
    return list(dict.fromkeys(_ITEM_ID.findall(markdown)))


def load_item_ids(export: Path, full: Path) -> list[str] | None:
    """The ids of every item a digest holds (the brief rebuilds its posts from them): the `.items.json` that
    `xmd digest` writes beside the export, or, for a digest made before that file existed, its full digest.
    None when neither is there. The full digest is optional now, so the ids file is the one to trust."""
    items_file = export.with_suffix(".items.json")
    if items_file.exists():
        return json.loads(items_file.read_text(encoding="utf-8"))
    if full.exists():
        return digest_item_ids(full.read_text(encoding="utf-8"))
    return None


def digest_items(ids: list[str], storage: Path, history_days: int = 0) -> tuple[list[FeedItem], list[FeedItem]]:
    """(the digest's items, rebuilt from their `ids`; what was published in the `history_days` before the earliest
    of them, the "louder than usual" baseline). Read from a copy of the database at `storage`, so the real one is
    never touched, and flagged after silence as the digest did, so the same tweets are priority."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "xmd.db"
        shutil.copy2(storage, copy)
        store = Store(copy)
        try:
            items = store.get_many(ids)
            store.flag_after_silence(items)
            history: list[FeedItem] = []
            if history_days:
                dated = [i.published for i in items if i.published]
                since = min(dated) if dated else datetime.now(timezone.utc)
                history = store.published_between(since - timedelta(days=history_days), since)
        finally:
            store.close()
    return items, history


_WINDOW_LABEL = {"past 24h": "24h", "since last run": "lastrun"}


def window_kind(export_text: str) -> str:
    """The digest window a brief was made from ("24h" or "lastrun"), read off the export's header line
    (`# X to MD export — ... (past 24h)` or `(since last run)`, see digest/export.py); "" if the header
    names neither (an export written before the label existed)."""
    first_line = export_text.split("\n", 1)[0]
    return next((kind for label, kind in _WINDOW_LABEL.items() if f"({label})" in first_line), "")


def brief_stamp(now: datetime, kind: str, tz: tzinfo) -> str:
    """The brief's file stem: date, the hour in 12-hour form (`9pm`, `6am`) on the `tz` clock (config's
    `timezone:`) and the window kind, e.g. `2026-09-22-9pm-24h`. `kind` is "" when `window_kind` couldn't
    read it (an older export): the stem then carries no window suffix."""
    now = now.astimezone(tz)
    hour = now.strftime("%I%p").lstrip("0").lower()
    return f"{now.strftime('%Y-%m-%d')}-{hour}" + (f"-{kind}" if kind else "")


def load_run(run_dir: Path) -> tuple[dict, list[dict]]:
    """(manifest, chunk records in run order) of a run saved by runner.write_run."""
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    records = [
        json.loads((run_dir / f"{row['chunk']}.json").read_text(encoding="utf-8")) for row in manifest["chunks"]
    ]
    return manifest, records


def _rank(group: str, levels: dict[str, str], recap_groups: frozenset[str]) -> tuple[int, str]:
    """Where a group sorts: high, normal, low, then the recap groups; ties alphabetically."""
    if group in recap_groups:
        return 3, group
    return LEVEL_ORDER.index(levels.get(group, "normal")), group


def _section_of(ids: list[int], mapping: dict, levels: dict, recap_groups: frozenset[str]) -> str:
    """The section an item is filed under: the group most of its posts are from (a tie goes to the more
    important group). X is the only platform so far."""
    groups = Counter(mapping[str(n)].get("group") or "" for n in ids)
    best = min(groups, key=lambda g: (-groups[g], _rank(g, levels, recap_groups)))
    return section_label(section_key_for("x", best))


def summary_items(
    records: list[dict], mapping: dict, repeated: list[tuple[int, ...]], levels: dict[str, str],
    recap_groups: frozenset[str],
) -> tuple[list[BriefItem], int, int]:
    """(the checked items of every chunk that worked, how many were dropped for having no real source, how many
    for repeating an earlier item of their chunk: the model looping, which on 2026-10-15 padded 6 stories out to
    34 items). A repeated headline is a repeat; in a reply that repeats one, an item citing the same posts as an
    earlier one is too, since a loop rewords as well as copies. Elsewhere two items citing one post are two
    stories the post told (in the saved runs, such pairs shared few words)."""
    kept: list[BriefItem] = []
    dropped = repeats = 0
    stories = [set(group) for group in repeated]
    for record in records:
        if not record.get("ok") or record.get("reply") is None:
            continue
        chunk_ids = set(record["ids"])
        heads = [" ".join(re.findall(r"\w+", i["headline"].lower())) for i in record["reply"]["items"]]
        looping = len(set(h for h in heads if h)) < len([h for h in heads if h])
        seen_heads: set[str] = set()
        seen_ids: set[frozenset[int]] = set()
        for item, head in zip(record["reply"]["items"], heads):
            ids = list(dict.fromkeys(n for n in item["ids"] if n in chunk_ids))
            headline, detail = item["headline"].strip(), item["detail"].strip()
            if not ids or not (headline or detail):
                dropped += 1
                continue
            if head in seen_heads or (looping and frozenset(ids) in seen_ids):
                repeats += 1
                continue
            seen_heads |= {head} - {""}
            seen_ids.add(frozenset(ids))
            kept.append(BriefItem(
                tier=record["tier"],
                section=_section_of(ids, mapping, levels, recap_groups),
                headline=headline,
                detail=detail,
                ids=tuple(ids),
                trending=any(len(story & set(ids)) >= 2 for story in stories),
            ))
    return kept, dropped, repeats


def _localized(item: FeedItem, translated: Translated | None) -> tuple[FeedItem, list]:
    """`item` with its own words and the post it retweets swapped for their translations, where `translated` has
    one, and the translations used (none: `item` itself comes back)."""
    if translated is None:
        return item, []
    own = translated(item.own_comment) if item.own_comment else None
    quoted = translated(item.retweet_of_text) if item.retweet_of_text else None
    if not own and not quoted:
        return item, []
    changes: dict[str, str] = {}
    if own:
        changes.update(full_text=own.text, text=own.text)
    elif not item.own_comment:  # a retweet's copy of the original: it must not reappear beside the translation
        changes.update(full_text="", text="")
    if quoted:
        changes["retweet_of_text"] = quoted.text
    return replace(item, **changes), [t for t in (own, quoted) if t]


def _quoted_original(original: str, found: list) -> list[str]:
    """A translated priority tweet's `original` markdown, whole, as a quote under the translation."""
    names = ", ".join(dict.fromkeys(LANGUAGE_NAMES.get(t.lang, t.lang) for t in found))
    text = f"🌐 *{names}:* {original}"
    return [f"> {line}" if line else ">" for line in text.split("\n")] + [""]


def _priority_block(item: FeedItem, translated: Translated | None = None) -> list[str]:
    """A priority tweet in full, like render._item_block but with its pictures first and a blank line after
    each, and the text below them as their caption; translated, with the original quoted under it."""
    heading = f"#### {_md(item.source)} <!-- item:{item.id} --> [Post Link]({item.url})"
    if item.published:
        heading += f" · {item.published.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M')} UTC"
    lines = [heading, ""] + _pictures(item.images, item.url)
    shown, found = _localized(item, translated)
    body = body_md(shown)
    if found:
        return lines + [body + _not_in_original(found), ""] + _quoted_original(body_md(item), found)
    return lines + ([body, ""] if body else [])


def _retweeted_block(group: Retweeted, translated: Translated | None = None) -> list[str]:
    """A post several priority tweets retweet, like _priority_block (pictures first, translated with the original
    quoted under it), with what each of them said about it listed below."""
    shown_on = (group.original or group.plain[0]).url if group.images else ""  # the post the pictures are on
    lines = [retweeted_heading(group), ""] + _pictures(group.images, shown_on)
    if group.original:
        shown, found = _localized(group.original, translated)
        body, original = body_md(shown), body_md(group.original)
    else:
        found = [t for t in [translated(group.text) if translated else None] if t]
        body, original = words_md(found[0].text if found else group.text), words_md(group.text)
    if found:
        lines += [body + _not_in_original(found), ""] + _quoted_original(original, found)
    elif body:
        lines += [body, ""]
    return lines + retweet_comments(group, translated) + [""]


def _retweeted_one_liner(group: Retweeted, translated: Translated | None = None) -> list[str]:
    """A post several priority tweets retweet as one line, with what each of them said one line each under it."""
    found = translated(group.text) if translated else None
    link = f" [↗]({group.original.url})" if group.original else ""
    lines = [f"- 🔁 **@{_md(group.author.lstrip('@'))}** — retweeted {_count(len(group.retweets), 'time')}"
             f" · {_inline(found.text if found else group.text, PRIORITY_LINE_CHARS)}{link}"
             + (_not_in_original([found]) if found else "")]
    if found:
        lines.append(_original_line([found], group.text, PRIORITY_LINE_CHARS, indent="  "))
    return lines + retweet_comments(group, translated, PRIORITY_LINE_CHARS, indent="  ")


def _render_priority(
    items: list[FeedItem], priority_sources: frozenset[str], translated: Translated | None = None,
) -> list[str]:
    """Priority tweets in full: first, once each, the posts several of them retweet, with their comments (see
    render.shared_retweets); then the others, by source."""
    groups, rest = shared_retweets(items)
    lines: list[str] = []
    for group in groups:
        lines += (["---", ""] if lines else []) + _retweeted_block(group, translated)
    for _source, batch in _grouped_chronological(rest, priority_sources):
        for item in batch:
            lines += (["---", ""] if lines else []) + _priority_block(item, translated)
    return lines


def _one_liner(item: FeedItem, limit: int, translated: Translated | None, caption: bool = False) -> list[str]:
    """A post as one line (a list entry, or with `caption` an image's caption), translated where it has to be,
    with the original quoted under it."""
    shown, found = _localized(item, translated)
    if caption:
        line = _post_line(shown, limit)[2:]  # [2:] drops the list dash
    else:
        line = _retweet_line(shown, limit) if shown.is_pure_retweet else _post_line(shown, limit)
    if not found:
        return [line]
    original = item.retweet_of_text if not caption and item.is_pure_retweet else _line_text(item)
    return [line + _not_in_original(found), _original_line(found, original, limit, indent="" if caption else "  ")]


def _cites(ids: tuple[int, ...], mapping: dict) -> str:
    links = [f"[{_md(mapping[str(n)]['source'])}]({mapping[str(n)]['url']})" for n in ids[:MAX_CITES]]
    return " · ".join(links) + (f" +{len(ids) - MAX_CITES}" if len(ids) > MAX_CITES else "")


def _theme_cites(ids: tuple[int, ...], mapping: dict) -> str:
    """A recap theme's posts as links, for the reader who picks it to open them: a source's posts together, its
    name linking the first and a number each of the others. Past MAX_THEME_IDS (a server that ignored the schema,
    a run made before the cap) the rest are only counted."""
    by_source: dict[str, list[str]] = defaultdict(list)
    for n in ids[:MAX_THEME_IDS]:
        by_source[mapping[str(n)]["source"]].append(mapping[str(n)]["url"])
    return " · ".join(
        " ".join(f"[{k + 1 if k else _md(source)}]({url})" for k, url in enumerate(urls))
        for source, urls in by_source.items()) + (f" +{len(ids) - MAX_THEME_IDS}" if len(ids) > MAX_THEME_IDS else "")


def _item_line(item: BriefItem, mapping: dict) -> str:
    line = ("🔥 " if item.trending else "") + f"**{_inline(item.headline, 0)}**"
    if item.detail:
        line += f" — {_inline(item.detail, 0)}"
    line += f" ({(_theme_cites if item.tier == RECAP else _cites)(item.ids, mapping)})"
    return f"- {line}"


def _lead(label: str, topics: dict[str, list[Topic]], summaries: dict[str, str]) -> list[str]:
    """The top of a section: what it was about (a model's summary) and the names that were louder than usual
    (counted), as quotes so they stand apart from the bullets below."""
    paragraphs = []
    if summaries.get(label):
        paragraphs.append(f"> **In short:** {_inline(summaries[label], 0)}")
    if topics.get(label):
        loud = " · ".join(
            f"**{_md(t.term)}** ({t.posts} posts from {_count(t.sources, 'account')}, usually ~{t.usual:.0f})"
            for t in topics[label])
        paragraphs.append(f"> 🔥 **Louder than usual:** {loud}")
    lines: list[str] = []
    for k, paragraph in enumerate(paragraphs):
        lines += [">", paragraph] if k else [paragraph]
    return lines + [""] if lines else []


def build_brief(
    items: list[FeedItem],
    now: datetime,
    records: list[dict],
    mapping: dict[str, dict],
    repeated: list[tuple[int, ...]],
    *,
    priority_sources: frozenset[str] = frozenset(),
    recap_groups: frozenset[str] = frozenset(),
    levels: dict[str, str] | None = None,
    similarity: float = DEFAULT_SIMILARITY,
    snippet_chars: int = DEFAULT_SNIPPET_CHARS,
    retweet_chars: int = DEFAULT_RETWEET_CHARS,
    media_chars: int = DEFAULT_MEDIA_CHARS,
    full_name: str = "",
    model_line: str = "",
    topics: dict[str, list[Topic]] | None = None,
    summaries: dict[str, str] | None = None,
    translated: Translated | None = None,
    cuts: Cuts | None = None,
    fetch_report: FetchReport | None = None,
    ads: list[FeedItem] | None = None,
    top: list[str] | None = None,
) -> Brief:
    """The brief for the window's `items`, from a run's chunk `records` (see load_run). `mapping` and `repeated`
    come from the frozen export the run read; `levels` are the group levels the run used.
    `topics` and `summaries` (section label -> ...) open the sections they belong to, when given. `translated`
    is asked about every text the brief shows word for word (see translate.py): what it translates is shown
    translated, the original quoted under it. `cuts` says what to leave out to keep a share of the day. `ads` are the
    posts the run found to be ads (scripts/run_system.py), left out of `items` by the caller: the brief ends with a
    link to each. `top` is the feeds' block (xmd/feeds/announce.py), ready-made and escaped: it opens the brief,
    under its size line, and is put in after everything is counted, so `stats` and every --keep cut are the X part's
    alone. Given at all (even empty), the brief is titled "Daily brief" rather than "X brief"."""
    levels = levels or {}
    ads = ads or []
    ad_urls = {i.url for i in ads}
    topics, summaries = topics or {}, summaries or {}
    by_url = {i.url: i for i in items}
    tiers = {i.id: tier_of(i, priority_sources, recap_groups) for i in items}
    kept, dropped, repeats = summary_items(records, mapping, repeated, levels, recap_groups)
    cuts = cuts or Cuts()
    words = Counter()  # by band, for the report
    band_lengths: Counter = Counter()  # by band, as brief_length weighs them: what a share of the day is cut with

    def band(name: str, lines: list[str]) -> list[str]:
        counted_words, images = measure("\n".join(lines))
        words[name] += counted_words
        band_lengths[name] += brief_length(_content_lines(lines), images)
        return lines

    # posts without a usable summary: their chunk failed or was never run
    covered = {n for r in records if r.get("ok") and r.get("reply") is not None for n in r["ids"]}
    loose = [by_url[m["url"]] for n, m in mapping.items() if int(n) not in covered and m["url"] in by_url]
    absent = sum(1 for m in mapping.values() if m["url"] not in by_url and m["url"] not in ad_urls)

    # stories: one made only of recap-group posts (its image tweets included) belongs to that group's section
    recap_stories: dict[str, list] = defaultdict(list)
    general = []
    for story in find_stories(items, similarity):
        if all(tiers[i.id] != PRIORITY and in_recap_group(i, recap_groups) for i in story.items):
            recap_stories[section_key(story.items[0])].append(story)
        else:
            general.append(story)

    filed: dict[tuple[str, str], list[BriefItem]] = defaultdict(list)
    for item in kept:
        filed[(item.section, item.tier)].append(item)

    ordered = sorted(sectioned(items), key=lambda kv: _rank(kv[0].partition("/")[2], levels, recap_groups) + (kv[0],))
    sections: list[tuple[str, int, list[str]]] = []  # (label, entries, lines)
    for key, sec_items in ordered:
        label_ = section_label(key)
        by_tier = defaultdict(list)
        for item in sec_items:
            by_tier[tiers[item.id]].append(item)
        body: list[str] = []
        shown = 0

        if by_tier[MEDIA]:
            block = [f"### 🖼 Images — {len(by_tier[MEDIA])}", ""]
            grouped = [i for _source, batch in _grouped_chronological(by_tier[MEDIA], priority_sources) for i in batch]
            for item in (i for i in grouped if cuts.keeps_pictures(i)):
                block += _pictures(item.images, item.url)  # pictures first, then the caption
                block += [*_one_liner(item, media_chars, translated, caption=True), ""]
            captioned = [i for i in grouped if not cuts.keeps_pictures(i) and cuts.keeps_caption(i)]
            for item in captioned:  # cut to keep a share of the day: a line, and the picture a click away
                first, *rest = _one_liner(item, snippet_chars, translated)
                block += [first.replace("- ", "- 🖼 ", 1), *rest]
            linked = [i for i in grouped if not cuts.keeps_pictures(i) and not cuts.keeps_caption(i)]
            if captioned:
                block.append("")
            if linked:
                block += [f"🖼 {len(linked)} more: " + " · ".join(f"[{_md(i.source)}]({i.url})" for i in linked), ""]
            body += band("images", block)
            shown += len(by_tier[MEDIA])

        posts = filed[(label_, REGULAR)]
        if posts:
            body += band("summary", [f"### Summary — {_count(len(posts), 'item')}", "",
                                     *(_item_line(i, mapping) for i in posts), ""])
            shown += len(posts)

        themes = filed[(label_, RETWEET)]
        if themes:
            body += band("retweet themes", [f"### 🔁 Retweets — {_count(len(themes), 'theme')}", "",
                                            *(_item_line(i, mapping) for i in themes), ""])
            shown += len(themes)

        left = [i for i in loose if section_key(i) == key and tiers[i.id] in (REGULAR, RETWEET)]
        if left:
            block = [f"### Not summarized — {_count(len(left), 'post')}", "",
                     "*The model gave no usable summary for these, so they are shown as one-liners.*", ""]
            for _source, batch in _grouped_chronological(left, priority_sources):
                for i in batch:
                    block += _one_liner(i, retweet_chars if i.is_pure_retweet else snippet_chars, translated)
            body += band("not summarized", block + [""])
            shown += len(left)

        if by_tier[RECAP] or recap_stories[key]:  # a story of its image tweets alone still goes here
            recap_items = filed[(label_, RECAP)]
            block = ["### Recap", ""]
            if by_tier[RECAP]:
                # the links shown; the rest are in no theme, or past a theme's cap: only the full digest has them
                linked = len({n for i in recap_items for n in i.ids[:MAX_THEME_IDS]})
                picture = f"{_count(len(recap_items), 'theme')} linking {linked} of them" if recap_items else "no usable summary"
                note = (f"*Recap group: {_count(len(by_tier[RECAP]), 'item')} from "
                        f"{_count(len({i.source for i in by_tier[RECAP]}), 'source')}, {picture}.*")
                block += [note + (f" [full digest]({full_name})" if full_name else ""), ""]
            if recap_items:
                block += [*(_item_line(i, mapping) for i in recap_items), ""]
            if recap_stories[key]:
                block += [f"**Repeated in this group — {len(recap_stories[key])}**", "",
                          *_story_lines(recap_stories[key], priority_sources, snippet_chars, translated), ""]
            body += band("recap", block)
            shown += len(recap_items) or 1

        if body:
            body = band("section summary", _lead(label_, topics, summaries)) + body
            sections.append((label_, shown, [f'<a id="{html.escape(label_)}"></a>', f"## {label_}", "", *body]))

    priority = [i for i in items if tiers[i.id] == PRIORITY]
    if cuts.priority_one_liners:
        groups, rest = shared_retweets(priority)
        one_liners = [line for group in groups for line in _retweeted_one_liner(group, translated)]
        one_liners += [line for _source, batch in _grouped_chronological(rest, priority_sources)
                       for i in batch for line in _one_liner(i, PRIORITY_LINE_CHARS, translated)]
        priority_body = ["*Cut to one line each to keep the brief short; the full tweets are behind the links.*",
                         "", *one_liners, ""]
    else:
        priority_body = _render_priority(priority, priority_sources, translated)
    priority_lines = band("priority", [
        '<a id="★ Priority"></a>', "## ★ Priority", "", *priority_body,
    ]) if priority else []
    trending_lines = band("trending", _trending_block(general, priority_sources, snippet_chars, translated))

    # the top of the file: the date, then only how big it is and where the full digest is
    cited = {n for i in kept for n in i.ids}
    regular_posts = sum(1 for r in records if r["tier"] == REGULAR for _ in r["ids"])
    regular_cited = sum(1 for r in records if r["tier"] == REGULAR for n in r["ids"] if n in cited)
    title = "Daily brief" if top is not None else "X brief"
    lines = [f"# {title} — {now.strftime('%Y-%m-%d')}", ""]
    estimate_at = len(lines)
    lines.append("")  # the size goes here once the rest is counted
    lines.append("")

    entries = []
    if priority:
        entries.append(f"- [★ Priority](#{_fragment('★ Priority')}) — {_count(len(priority), 'tweet')}")
    if general:
        entries.append(f"- [Trending](#Trending) — {_stories(len(general))}")
    entries += [f"- [{name}](#{_fragment(name)}) — {n} entr{'y' if n == 1 else 'ies'}" for name, n, _ in sections]
    if len(entries) > 1:
        lines += entries + [""]
    lines += priority_lines + trending_lines
    for _name, _n, section_lines in sections:
        lines += section_lines

    notes = []
    if dropped:
        notes.append(f"{_count(dropped, 'summary item')} dropped: no cited post was in its chunk")
    if repeats:
        notes.append(f"{_count(repeats, 'summary item')} dropped: the model repeated an earlier item")
    if loose:
        notes.append(f"{_count(len(loose), 'post')} without a summary (chunk failed or not run)")
    closing = (["*" + "; ".join(notes) + ".*"] if notes else []) + ([_ads_line(ads)] if ads else [])
    if closing:
        lines += ["---", ""] + [line for paragraph in closing for line in (paragraph, "")]
    # what the fetch could not do (accounts not found, sources that failed): the brief is all a reader away from
    # the machine sees of the run, so it ends with it and its first line says it is there
    lines += fetch_report_lines(fetch_report, now)

    text = "\n".join(lines)
    total_words, total_images = measure(text)
    content_lines = _content_lines(lines)
    lines[estimate_at] = (f"**{size_line(content_lines, total_images)}**" + _fitted_note(cuts, items, tiers)
                          + (f" · [full digest]({full_name})" if full_name else "")
                          + (f" · {fetch_note(fetch_report)}" if fetch_note(fetch_report) else ""))
    if top:  # after the count: the feeds' block is no part of the day the size line and --keep measure
        lines[estimate_at + 2:estimate_at + 2] = top + [""]
    if model_line:  # provenance for whoever debugs it, invisible when reading
        lines.append(f"<!-- {model_line} -->")
    return Brief("\n".join(lines) + "\n", {
        "words": total_words, "images": total_images, "lines": content_lines,
        "length": round(brief_length(content_lines, total_images), 1),
        "bands": dict(words),
        "band_lengths": {name: round(n, 1) for name, n in band_lengths.items()},
        "summary_items": len(kept), "dropped_items": dropped, "repeated_items": repeats,
        "trending_items": sum(1 for i in kept if i.trending),
        "section_summaries": len(summaries), "louder_topics": sum(len(v) for v in topics.values()),
        "posts_without_summary": len(loose), "posts_absent_from_the_database": absent,
        "regular_posts": regular_posts, "regular_posts_cited": regular_cited, "hidden_ads": len(ads),
    })


def _ads_line(ads: list[FeedItem]) -> str:
    """The brief's closing line on the posts hidden as ads: a link to each, by account, oldest first, so a post the
    model took for an ad by mistake is one click away."""
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    by_source: dict[str, list[FeedItem]] = defaultdict(list)
    for item in sorted(ads, key=lambda i: i.published or oldest):
        by_source[item.source].append(item)
    accounts = [f"{_md(source)} ({' · '.join(f'[{k}]({i.url})' for k, i in enumerate(posts, 1))})"
                for source, posts in by_source.items()]
    return f"*Hidden as ads (`ads:off` in sources/x.md): {', '.join(accounts)}.*"


def _fitted_note(cuts: Cuts, items: list[FeedItem], tiers: dict[str, str]) -> str:
    """What the header says was left out to keep a share of the day, or "" when nothing was."""
    if cuts.keep is None:
        return ""
    media = [i for i in items if tiers[i.id] == MEDIA]
    parts = []
    with_pictures = sum(1 for i in media if cuts.keeps_pictures(i))
    if with_pictures < len(media):
        parts.append(f"{with_pictures} of {_count(len(media), 'image tweet')} with pictures")
    if cuts.priority_one_liners:
        parts.append("priority tweets as one-liners")
    return f" · kept {cuts.keep:g}%" + (f": {', '.join(parts)}" if parts else "")
