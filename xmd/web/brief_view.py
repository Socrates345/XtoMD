"""The newest brief as HTML, for its reading page, without a markdown dependency.

It reads only what the briefs write: `#` headings, `<a id="...">` anchors, `-` and `1.` lists, `>` quotes, `---`
rules, `**bold**`, `*italic*`, `` `code` ``, links and images. A brief carries other people's words (posts,
feed titles), so every piece of text is escaped first and only then given markup: nothing it holds becomes a tag.
A link goes only to http(s) or to a `#` anchor of the brief; anything else stays as its text. Images are not loaded
(the page's CSP allows none from elsewhere): each becomes a link to its picture. HTML comments are dropped.
"""

from __future__ import annotations

import re
from html import escape, unescape

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_ANCHOR = re.compile(r'\s*<a (?:id|name)="([^"]*)"\s*>\s*</a>\s*')
_HEADING = re.compile(r"(#{1,6})\s+(.*)")
_BULLET = re.compile(r"\s*[-*+]\s+(.*)")
_NUMBERED = re.compile(r"\s*\d+[.)]\s+(.*)")
_RULE = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*")
_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;[^)]*&quot;)?\)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;[^)]*&quot;)?\)")
_SIZE = re.compile(r"\|\d+(?:x\d+)?$")  # the width Obsidian shows a picture at, after its text
_CODE = re.compile(r"`([^`]+)`")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])")
_SAFE_URL = re.compile(r"(?:https?://|#)[^\s\"'<>`]*", re.I)


def _href(url: str) -> str:
    """The escaped url if it may be followed (http(s) or an anchor of the brief), else ""."""
    url = unescape(url)  # the text was escaped once already: undone for the check, redone below
    return escape(url, quote=True) if _SAFE_URL.fullmatch(url) else ""


def _inline(text: str) -> str:
    """One line of markdown, as HTML: escaped first, then given its markup."""
    html = escape(text, quote=True)
    codes: list[str] = []

    def keep_code(m: re.Match) -> str:  # code spans hold their text as it is: kept aside from the other rules
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    def image(m: re.Match) -> str:
        href = _href(m.group(2))
        alt = _SIZE.sub("", m.group(1))
        label = f"picture{': ' + alt if alt else ''}"
        return f'<a class="pic" href="{href}" rel="noreferrer">{label}</a>' if href else label

    def link(m: re.Match) -> str:
        href = _href(m.group(2))
        if not href:
            return m.group(1)
        outside = "" if href.startswith("#") else ' rel="noreferrer" target="_blank"'
        return f'<a href="{href}"{outside}>{m.group(1)}</a>'

    html = _CODE.sub(keep_code, html)
    html = _IMAGE.sub(image, html)
    html = _LINK.sub(link, html)
    html = _BOLD.sub(r"<strong>\1</strong>", html)
    html = _ITALIC.sub(r"<em>\1</em>", html)
    return re.sub("\x00(\\d+)\x00", lambda m: codes[int(m.group(1))], html)


def render(markdown: str) -> str:
    """The brief's markdown as HTML (a fragment, to go inside the page's <article>)."""
    out: list[str] = []
    paragraph: list[str] = []
    open_list = ""  # "ul", "ol" or ""
    quote: list[str] = []

    def flush() -> None:
        nonlocal open_list
        if paragraph:
            out.append("<p>" + "<br>".join(_inline(line) for line in paragraph) + "</p>")
            paragraph.clear()
        if quote:
            out.append("<blockquote>" + "<br>".join(_inline(line) for line in quote) + "</blockquote>")
            quote.clear()
        if open_list:
            out.append(f"</{open_list}>")
            open_list = ""

    def item(kind: str, text: str) -> None:
        nonlocal open_list
        if open_list != kind:
            flush()
            out.append(f"<{kind}>")
            open_list = kind
        box = {"[ ] ": "☐ ", "[x] ": "☑ "}.get(text[:4], "")  # a task: the page only shows its box
        out.append(f"<li>{box}{_inline(text[4:] if box else text)}</li>")

    for line in _COMMENT.sub("", markdown.replace("\r\n", "\n")).split("\n"):
        anchor = _ANCHOR.fullmatch(line)
        if anchor:
            flush()
            out.append(f'<a id="{escape(anchor.group(1), quote=True)}"></a>')
        elif not line.strip():
            flush()
        elif _RULE.fullmatch(line):
            flush()
            out.append("<hr>")
        elif m := _HEADING.fullmatch(line.strip()):
            flush()
            level = len(m.group(1))
            out.append(f"<h{level}>{_inline(m.group(2))}</h{level}>")
        elif line.lstrip().startswith(">"):
            if paragraph or open_list:
                flush()
            quote.append(line.lstrip()[1:].strip())
        elif m := _BULLET.fullmatch(line):
            item("ul", m.group(1))
        elif m := _NUMBERED.fullmatch(line):
            item("ol", m.group(1))
        elif open_list and line[0].isspace():  # the rest of the item above it: a video's thumbnail
            out[-1] = f"{out[-1].removesuffix('</li>')}<br>{_inline(line.strip())}</li>"
        else:
            if open_list or quote:
                flush()
            paragraph.append(line.strip())
    flush()
    return "\n".join(out)
