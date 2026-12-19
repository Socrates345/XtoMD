"""A `recap:on` feed summed up by the model, and listed by title whenever that fails."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from xmd.core.gate import blocked
from xmd.feeds.briefs import write_briefs
from xmd.feeds.config import feed_paths, read_feeds
from xmd.feeds.fetch import Fetched
from xmd.feeds.parse import Entry, Parsed
from xmd.feeds.recap import CHUNK_POSTS, Summarizer, checked, model_settings
from xmd.feeds.store import FeedStore
from xmd.summary.engine import EngineError

NOW = datetime(2026, 12, 19, 17, 0, tzinfo=timezone.utc)
NEWS = "https://news.example.org/rss"


class FakeEngine:
    def __init__(self, *replies):
        self.replies, self.asked = list(replies), []

    def complete_json(self, system, user, schema, max_tokens):
        self.asked.append(user)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, None


def _item(headline, detail, *ids):
    return {"headline": headline, "detail": detail, "ids": list(ids)}


def _brief(tmp_path, engine, count=4):
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "rss.md").write_text(f"{NEWS} | name:Example News | recap:on\n", encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {tmp_path / 'xmd.db'}\ndigest_dir: {tmp_path / 'digests'}\n", encoding="utf-8")
    store = FeedStore(feed_paths(config).db)
    store.sync(read_feeds(feed_paths(config)), NOW)
    store.record(Fetched(url=NEWS, status="ok"), Parsed(title="News", entries=[
        Entry(key=str(k), url=f"https://news.example.org/{k}", title=f"Story {k}", subtitle=f"About thing {k}",
              published=NOW - timedelta(hours=1)) for k in range(1, count + 1)]), NOW)
    [written], failed = write_briefs(config, NOW, sum_up=Summarizer(engine=engine))
    assert failed == [] and store.pending() == []
    return written.brief.read_text(encoding="utf-8")


def test_a_recap_feed_is_summed_up_with_links_and_what_is_left_is_listed(tmp_path):
    engine = FakeEngine({"items": [_item("Two flaws exploited", "Fixes are out.", 1, 3), _item("Arrests", "", 2)]})
    text = _brief(tmp_path, engine)
    assert text.startswith("# RSS brief — 2026-12-19\n") and not blocked(text)
    assert text.split("new to read", 1)[-1].endswith(
        "- **Example News** · 4 new, summed up\n"
        "  - **Two flaws exploited** — Fixes are out. [1](https://news.example.org/1) · [2](https://news.example.org/3)\n"
        "  - **Arrests** [1](https://news.example.org/2)\n"
        "  - [Story 4](https://news.example.org/4)\n")
    assert "[1] Story 1 — About thing 1" in engine.asked[0]


@pytest.mark.parametrize("reply", [EngineError("down"), RuntimeError("odd"), {"items": "x"}, {}])
def test_without_a_usable_reply_every_title_has_its_line_and_the_brief_says_so(tmp_path, reply):
    text = _brief(tmp_path, FakeEngine(reply))
    assert "· 4 new *(no summary: the model gave none)*\n" in text
    assert text.count("\n  - [Story ") == 4


def test_an_item_the_gate_would_refuse_is_left_out_and_its_posts_listed(tmp_path):
    text = _brief(tmp_path, FakeEngine({"items": [_item("A javascript: link", "", 1, 2, 3, 4)]}))
    assert not blocked(text) and text.count("\n  - [Story ") == 4


def test_a_long_day_is_summed_up_in_parts_and_numbers_map_back(tmp_path):
    engine = FakeEngine({"items": [_item("First part", "", *range(1, CHUNK_POSTS + 1))]},
                        {"items": [_item("Second part", "", 1, 2)]})
    text = _brief(tmp_path, engine, CHUNK_POSTS + 2)
    assert f"**Second part** [1](https://news.example.org/{CHUNK_POSTS + 1})" in text and "[Story" not in text


def test_invented_figures_unknown_ids_and_repeats_are_dropped():
    texts = {1: "Story one hits 5 banks", 2: "Story two"}
    reply = {"items": [_item("Hits 900 banks", "", 1), _item("Hits 5 banks", "", 1, 9), _item("Again", "", 1),
                       _item("No post", "", 7), _item("Bool", "", True), "junk", _item("", "x", 2)]}
    assert [(i.headline, i.posts) for i in checked(reply, texts)] == [("Hits 5 banks", (1,))]


def test_the_models_settings_come_from_env_file_unless_the_environment_names_a_server(tmp_path, monkeypatch):
    for name in ("XMD_LLM_BASE_URL", "XMD_LLM_MODEL", "XMD_LLM_API_KEY", "XMD_LLM_EXTRA_BODY"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_text("OTHER_KEY=no\nXMD_LLM_BASE_URL=https://llm.example/v1  # the server\n"
                   "XMD_LLM_EXTRA_BODY='{\"a\":{\"b\":true}}'\n", encoding="utf-8")
    found = model_settings(env)
    assert sorted(found) == ["XMD_LLM_BASE_URL", "XMD_LLM_EXTRA_BODY"]
    assert found["XMD_LLM_BASE_URL"] == "https://llm.example/v1" and json.loads(found["XMD_LLM_EXTRA_BODY"]) == {"a": {"b": True}}
    monkeypatch.setenv("XMD_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    assert model_settings(env) == {"XMD_LLM_BASE_URL": "http://127.0.0.1:1/v1"}
