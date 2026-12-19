"""The summary of a `recap:on` feed in the RSS brief: its new posts as a few items to read, written by the model that
summarizes the tweets, instead of a list of titles.

The brief never depends on it. The server is asked once and not waited for; when it is down, refuses or replies with
something unusable, the feed's posts are listed one per line and the brief says so (announce.py). What the model
writes is checked as every other reply is: an item citing no post of its own, or holding a number, handle or ticker
its posts don't have, is dropped, and its posts are listed by their titles.
"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import Language
from ..summary.engine import (API_KEY_ENV_VAR, BASE_URL_ENV_VAR, DEFAULT_BASE_URL, DEFAULT_MODEL, EXTRA_BODY_ENV_VAR,
                              MODEL_ENV_VAR, Engine, EngineError, choose_model, list_models, parse_extra_body)
from ..summary.prompt import RECAP_FEED_PROMPT, bounded_schema, load_recap_feed_prompt
from ..summary.verify import support

MIN_POSTS = 3  # fewer have nothing to sum up: they are listed
CHUNK_POSTS = 40  # posts a call sums up: about 3,000 tokens, well inside an 8192-token context with the reply
MAX_ITEMS = 8  # items a call may write (prompts/recap_feed.md says the same)
REPLY_TOKENS = 2000
TIMEOUT = 180.0  # seconds for one call: a local model may have to be loaded first


def model_settings(env_file: Path) -> dict[str, str]:
    """The model server's four settings, from the environment, else from `.env` (the settings page's button and a
    hand-typed `xmd feeds brief` run without it loaded). No other line of the file is kept."""
    names = (BASE_URL_ENV_VAR, MODEL_ENV_VAR, API_KEY_ENV_VAR, EXTRA_BODY_ENV_VAR)
    found = {name: os.environ[name] for name in names if os.environ.get(name)}
    if BASE_URL_ENV_VAR in found:  # the environment names a server: the file's key is not for it
        return found
    try:
        lines = env_file.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return found
    for line in lines:
        name, _, value = line.strip().removeprefix("export ").partition("=")
        if name.strip() in names and name.strip() not in found:
            try:
                found[name.strip()] = " ".join(shlex.split(value, comments=True))
            except ValueError:  # an unclosed quote
                continue
    return found


@dataclass(frozen=True)
class RecapItem:
    headline: str
    detail: str
    posts: tuple[int, ...]  # indexes into the posts given


@dataclass
class Recap:
    items: list[RecapItem] = field(default_factory=list)
    error: str = ""  # why some or all of the posts have no summary


def checked(reply: dict, texts: dict[int, str]) -> list[RecapItem]:
    """The usable items of a reply. A post belongs to the first item citing it."""
    items: list[RecapItem] = []
    used: set[int] = set()
    raw = reply.get("items")
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("ids"), list):
            continue
        headline, detail = (" ".join(str(item.get(k) or "").split()) for k in ("headline", "detail"))
        cited = [n for n in dict.fromkeys(n for n in item["ids"] if type(n) is int) if n in texts]
        ids = tuple(n for n in cited if n not in used)
        if not headline or not ids:
            continue
        if support([{"headline": headline, "detail": detail, "ids": cited}], texts).flagged:
            continue
        used.update(ids)
        items.append(RecapItem(headline, detail, ids))
    return items


class Summarizer:
    """Sums up a feed's posts. The server is first asked when a feed needs it, so a brief without a `recap:on` feed
    asks nothing; once it has failed it is not asked again for the same brief."""

    def __init__(self, base_url: str = "", model: str = "", api_key: str = "", extra_body: dict | None = None,
                 language: Language | None = None, prompt: Path = RECAP_FEED_PROMPT, engine=None) -> None:
        self._base_url = base_url or DEFAULT_BASE_URL
        self._model = model or DEFAULT_MODEL
        self._api_key = api_key
        self._extra_body = extra_body or {}
        self.language = language
        self._prompt = prompt
        self._engine = engine
        self._down = ""

    @classmethod
    def from_env(cls, env_file: Path) -> Summarizer:
        """One for the server the environment or `env_file` names (LM Studio on this machine without either)."""
        said = model_settings(env_file)
        try:
            extra, problem = parse_extra_body(said.get(EXTRA_BODY_ENV_VAR, "")), ""
        except ValueError as exc:
            extra, problem = {}, f"{EXTRA_BODY_ENV_VAR}: {exc}"
        made = cls(said.get(BASE_URL_ENV_VAR, ""), said.get(MODEL_ENV_VAR, ""), said.get(API_KEY_ENV_VAR, ""), extra)
        made._down = problem
        return made

    def _connect(self):
        if self._engine is None:
            model, _note = choose_model(self._model, list_models(self._base_url, self._api_key))
            self._engine = Engine(model, self._base_url, self._api_key, TIMEOUT, extra_body=self._extra_body)
        return self._engine

    def _ask(self, system: str, message: str, schema: dict) -> dict:
        engine = self._connect()
        try:
            return engine.complete_json(system, message, schema, REPLY_TOKENS)[0]
        except EngineError as exc:
            if not exc.unanswered:
                raise
        return engine.complete_json(system, message, schema, REPLY_TOKENS)[0]  # a hosted server drops one now and then

    def __call__(self, source: str, posts: list[tuple[str, str]]) -> Recap:
        """The summary of `posts` ((title, first words) each) of the feed named `source`. Never raises."""
        out = Recap()
        if len(posts) < MIN_POSTS:
            return out
        for start in range(0, len(posts), CHUNK_POSTS):
            if self._down:
                break
            texts = {n: f"{title} — {words}" if words else title
                     for n, (title, words) in enumerate(posts[start:start + CHUNK_POSTS], 1)}
            message = f"Feed: {source}\n\n" + "\n".join(f"[{n}] {text}" for n, text in texts.items()) + "\n"
            try:
                system = load_recap_feed_prompt(self._prompt, self.language)
                items = checked(self._ask(system, message, bounded_schema(1, MAX_ITEMS)), texts)
            except Exception as exc:  # noqa: BLE001  (whatever it is, the brief is written without the summary)
                self._down = f"{type(exc).__name__}: {' '.join(str(exc).split())[:160]}"
                break
            if not items:
                out.error = "the model's reply had nothing usable"
            out.items += [RecapItem(i.headline, i.detail, tuple(start + n - 1 for n in i.posts)) for i in items]
        out.error = self._down or out.error
        if out.error:
            print(f"{source}: not (all) summed up, its other posts are listed by title: {out.error}")
        return out

    def close(self) -> None:
        if self._engine is not None and hasattr(self._engine, "close"):
            self._engine.close()
