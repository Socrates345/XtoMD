"""Scratch: render the real index.html with the screenshot's numbers, CSS inlined, for a local look."""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo
from jinja2 import Environment, FileSystemLoader, select_autoescape
from xmd.web.app import until_next

T = Path("xmd/web/templates")
line = lambda i, g: NS(group=g, key=f"@account{i}", options="", index=i, text="")
x = [line(i, g) for g, n in [("news", 13), ("news switzerland", 1), ("biz", 81), ("invests", 25), ("science & ai", 64), ("punks, xmr", 72), ("spammer but interesting", 37)] for i in range(n)]
feed = lambda i, sec, kind: NS(kind=kind, section=sec, handle=f"feed{i}", title="", state="12 posts", ok=True, moved_to="", line=NS(index=i, text=""))
feeds = [feed(i, s, "website" if s == "website" else "substack") for s, n in [("website", 13), ("ai & science", 7), ("biz", 8), ("culture", 1), ("philo, psycho", 4)] for i in range(n)]
chans = [feed(i, "youtube", "youtube") for i in range(277)]
s = NS(brief_name="b.md", brief_at="2026-12-15 18:14", brief_size="~1060 lines · 392 pictures", next_run="2026-12-16 18:00",
       running=False, keys={"XMD_TWEETAPI_KEY": True}, x_fetched_at="2026-12-15 18:12", x_report=NS(sources=281, clean=True),
       x_list=NS(lines=x, sha="", groups=[]), feeds=feeds, feed_list=NS(sha="", groups=[]), channels=chans, yt_list=NS(sha="", groups=[]))
paris = ZoneInfo("Europe/Paris")
env = Environment(loader=FileSystemLoader(T), autoescape=select_autoescape(default=True))
html = env.get_template("index.html").render(s=s, csrf="", remote=NS(host="xmd-vps-status", error=""), made_at="2026-12-16 15:20",
    clock="15:20 Paris", until=until_next(s.next_run, s.brief_at, paris, datetime(2026, 12, 16, 15, 20, tzinfo=paris)))
html = html.replace('<link rel="stylesheet" href="/style.css">', "<style>" + (T / "style.css").read_text() + "</style>")
Path("tmp_mockup/preview.html").write_text(html, encoding="utf-8")
print("ok")
