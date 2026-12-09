"""Assemble a saved run into the readable brief: Phase 2 (docs/digest-summary.md).

Reads a run (digests/.runs/<label>), the digest export it was made from, and the digest's
own posts (rebuilt from the item ids in `.export/<stamp>.items.json`, or in the full digest
of an older run, out of a copy of the database), and writes `digests/<date>-<hour>-<window>-brief.md` (e.g.
`2026-09-22-9pm-24h-brief.md`): priority tweets first and in full, then trending
stories, then each group's section in the order of its importance, with the image tweets
whole and the model's summaries linking to the tweets they cite. Each section opens with a
short summary of what it was about (one model call per section, the same model as the run,
cached in the run's folder) and the names that were louder than usual against the last 14
days. It checks every summary against what it was written from and prints only counts. With `language:` set in
sources.yaml, the tweets it shows word for word (priority, images, trending, the one-liners of a failed chunk) that
are in a language you don't read are translated, the original quoted under each (cached in the run's folder too).
A run made with --keep (or --keep given here) is cut to that share of the whole day (xmd/summary/budget.py): priority
tweets become one-liners when they would take more than half of it, or when the brief can't fit otherwise, and image
tweets keep their pictures only as far as the share allows. A brief never replaces an earlier one: when its name is taken, it gets a number (`...-brief-2.md`).

    python scripts\\assemble_brief.py                        # the newest run in digests/.runs
    python scripts\\assemble_brief.py --run qwen-qwen3.5-9b__A__20260920-152052
    python scripts\\assemble_brief.py --no-summaries          # counting only, no model call

Run it from the repo root so sources.yaml (priority sources, recap groups) is your real one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from a checkout, installed or not

from xmd.summary.brief import (  # noqa: E402
    brief_stamp, build_brief, digest_items, load_item_ids, load_run, size_line, summary_items, window_kind,
)
from xmd.summary.chunk import parse_export  # noqa: E402
from xmd.core.config import Language, load_config  # noqa: E402
from xmd.core.models import FetchReport  # noqa: E402
from xmd.summary.engine import API_KEY_ENV_VAR, Engine  # noqa: E402
from xmd.summary.prompt import load_section_prompt  # noqa: E402
from xmd.summary.runner import compression_label  # noqa: E402
from xmd.summary.sections import load_cache, save_cache, section_inputs, summarize_sections  # noqa: E402
from xmd.summary.topics import topics_by_section, usage_baseline  # noqa: E402
from xmd.summary import translate  # noqa: E402
from xmd.summary.budget import MAX_COMPRESSION, plan_cuts  # noqa: E402
from xmd.core.tiers import MEDIA, tier_of  # noqa: E402
from run_system import keep_share, no_minutes  # noqa: E402  (the script next to this one)

try:  # the feeds need feedparser: without it (a checkout updated without `pip install -e .`) the X brief is made alone
    from xmd.feeds import run as feeds  # noqa: E402
except ImportError:
    feeds = None

HISTORY_DAYS = 14  # what "louder than usual" is measured against
OLD_LINES_PER_MINUTE = 40  # a run saved with --time MIN (before --keep) is cut to MIN x this, as it was then


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _unused(path: Path) -> Path:
    """`path`, or when a file is there already, the first of `...-2.md`, `...-3.md` that isn't: a brief never
    replaces an earlier one."""
    k = 2
    candidate = path
    while candidate.exists():
        candidate = path.with_name(f"{path.stem}-{k}{path.suffix}")
        k += 1
    return candidate


def readlater_path(brief: Path) -> Path:
    """The Read later fragment beside a brief: its `-brief` becomes `-readlater` (`...-24h-brief-2.md` ->
    `...-24h-readlater-2.md`), never containing `-brief`, so nothing that looks for briefs takes it for one."""
    m = re.fullmatch(r"(.*)-brief(-\d+)?\.md", brief.name)
    name = f"{m.group(1)}-readlater{m.group(2) or ''}.md" if m else f"{brief.stem}-readlater.md"
    return _unused(brief.with_name(name))


def _write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _feeds_announcement(args: argparse.Namespace, tz):
    """What the feeds say in this brief, or None when there are none to say it (no rss.md, --no-feeds, or no
    feedparser). Never stops the brief: a failure here is one line, and the brief is made without the block."""
    if args.no_feeds or feeds is None or not feeds.listed(args.config):
        return None
    try:
        return feeds.announcement(args.config, tz)
    except Exception as exc:  # noqa: BLE001  (anything: the X brief must still be written)
        print(f"feeds: left out of this brief ({type(exc).__name__}: {str(exc)[:120]})")
        return None


def _engine(args: argparse.Namespace, run_engine: dict, timeout: float = 120) -> Engine:
    """The model for the calls made here: the run's own, unless --model / --base-url say otherwise."""
    return Engine(args.model or run_engine["model"], args.base_url or run_engine["base_url"], args.api_key, timeout,
                  run_engine.get("no_think", False), run_engine.get("extra_body"))


def _translation_line(done: translate.Translated, language: Language) -> str:
    """The translation step in one line: how many posts the brief shows translated, and from which languages."""
    if not (done.foreign or done.failed):
        return "translations: none needed"
    n = len(done.translations)
    by_language = Counter(language.name(t.lang) for t in done.translations.values())
    return (f"translations: {n} {'post' if n == 1 else 'posts'} translated into {language.translate_to}"
            + (f" ({', '.join(f'{k} {name}' for name, k in by_language.most_common())})" if by_language else "")
            + (f", {done.too_long} too long to translate" if done.too_long else ""))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Assemble a saved run into the readable brief.")
    ap.add_argument("--run", default="", help="run label (default: the newest in DIGESTS/.runs)")
    ap.add_argument("--config", default="sources.yaml", help="path to sources.yaml")
    ap.add_argument("--digests-dir", default="digests")
    ap.add_argument("--out", default="",
                    help="where to write the brief (default: DIGESTS/<date>-<hour>-<window>[-keep<N>]-brief.md, numbered "
                         "when that name is taken)")
    ap.add_argument("--keep", type=keep_share, default=None, metavar="PCT",
                    help="keep this share of the whole day, in percent (default: the run's own --keep, if it had one); "
                         "so any run can be re-cut without summarizing again")
    ap.add_argument("--time", type=no_minutes, help=argparse.SUPPRESS)  # replaced by --keep
    ap.add_argument("--no-summaries", action="store_true", help="do not call the model for section summaries")
    ap.add_argument("--no-translate", action="store_true",
                    help="show every tweet as posted, whatever `language:` in sources.yaml says (no model call for it)")
    ap.add_argument("--refresh", action="store_true", help="ask the model again even where an answer is cached")
    ap.add_argument("--no-feeds", action="store_true",
                    help="leave the feeds (sources/rss.md) out: no block at the top, no Read later fragment, and what"
                         " they have new waits for the next brief")
    ap.add_argument("--model", default="", help="model for the section summaries (default: the run's)")
    ap.add_argument("--base-url", default="", help="server for the section summaries (default: the run's)")
    ap.add_argument("--api-key", default=os.environ.get(API_KEY_ENV_VAR, ""),
                    help=f"only if the runtime wants one (default: ${API_KEY_ENV_VAR}; a key typed here stays in your shell history)")
    args = ap.parse_args(argv)

    try:  # first, as make_brief.py does: a broken config should not cost a look through the run first
        config = load_config(args.config)
    except (FileNotFoundError, ValueError) as exc:
        sys.exit(f"config error: {exc}")

    digests = Path(args.digests_dir)
    runs = digests / ".runs"
    if args.run:
        run = runs / args.run
    else:
        found = sorted((p for p in runs.glob("*") if (p / "run.json").exists()), key=lambda p: p.stat().st_mtime)
        if not found:
            print(f"no runs in {runs}")
            return 1
        run = found[-1]
    manifest, records = load_run(run)

    export = digests / ".export" / manifest["export"]["file"]
    stem = export.stem
    if not export.exists() or not export.with_suffix(".map.json").exists():
        print(f"{export} or its .map.json is missing: it holds the posts this run summarized, and the brief is "
              "assembled from them")
        return 1
    if _sha(export) != manifest["export"]["sha256"]:
        print(f"WARNING: {export.name} is not the export this run read (hash differs)")
    mapping = json.loads(export.with_suffix(".map.json").read_text(encoding="utf-8"))
    export_text = export.read_text(encoding="utf-8")
    _posts, repeated = parse_export(export_text, mapping)
    full = digests / f"{stem}.md"
    ids = load_item_ids(export, full)
    if ids is None:
        print(f"{export.with_suffix('.items.json')} is missing: it lists the items this brief is made from "
              f"(the full digest {full.name} would do, but it is missing too)")
        return 1

    fetch_path = export.with_suffix(".fetch.json")  # what the digest's fetch could not do, when it said anything
    fetch_report = FetchReport.from_json(fetch_path.read_text(encoding="utf-8")) if fetch_path.exists() else None

    items, history = digest_items(ids, config.storage, HISTORY_DAYS)
    if len(items) != len(ids):
        print(f"WARNING: {len(ids) - len(items)} of the digest's {len(ids)} items are no longer in the database")
    hidden = set((manifest.get("ads") or {}).get("hidden") or ())  # what the run found to be ads: never shown
    ads = [i for i in items if i.id in hidden]
    items = [i for i in items if i.id not in hidden]
    # the brief is dated when it is written, not when its digest was made: a run re-assembled hours later must not
    # carry the digest's hour. Shown on the configured clock.
    now = datetime.now(timezone.utc).astimezone(config.tz)

    engine, compression = manifest["engine"], compression_label(manifest)
    announced = _feeds_announcement(args, config.tz)
    levels = manifest.get("levels") or {}
    topics = topics_by_section(items, usage_baseline(history))

    summaries: dict[str, str] = {}
    kept, _dropped, _repeats = summary_items(records, mapping, repeated, levels, config.recap_groups)
    inputs = section_inputs(kept, mapping, topics)
    if inputs and not args.no_summaries:
        system = load_section_prompt(language=config.language)
        cache_path = run / "sections.json"
        cache = {} if args.refresh else load_cache(cache_path)

        def show(label: str, result, cached: bool) -> None:
            status = "cached" if cached else ("ok" if result.text else f"skipped: {(result.error or '').splitlines()[0][:100]}")
            print(f"  section summary {label}: {status}" + (f" ({len(result.text.split())} words)" if result.text else ""))

        print("section summaries:")
        with _engine(args, engine) as model:
            results = summarize_sections(model, inputs, system, cache, on_result=show)
        save_cache(cache_path, cache)
        summaries = {label: r.text for label, r in results.items() if r.text}
        print()

    def build(translated=None, cuts=None):
        return build_brief(
            items, now, records, mapping, repeated,
            priority_sources=frozenset(s.name for s in config.sources if s.priority),
            recap_groups=config.recap_groups,
            levels=levels,
            similarity=config.trending_similarity,
            snippet_chars=config.snippet_chars, retweet_chars=config.retweet_chars, media_chars=config.media_chars,
            full_name=full.name if full.exists() else "",  # the full digest is optional: no link to a file that isn't there
            topics=topics, summaries=summaries,
            model_line=f"Brief by {engine['model']}, {compression}, prompt {manifest['prompt']['sha256'][:8]}, run {run.name}",
            translated=translated, cuts=cuts, fetch_report=fetch_report, ads=ads,
            top=announced.block if announced is not None else None,
        )

    keep = args.keep or manifest.get("keep_percent")
    old_minutes = None if keep else manifest.get("time_budget")  # a run saved before --keep: its minutes, converted
    keep = None if keep == 100 else keep
    # the whole day is the brief as written, unless the run lowered the compression to fit: its summaries are then
    # shorter than the whole day's, and the run's own estimate of the whole day is the one to take (budget.py)
    lowered = manifest.get("compression_ratio", MAX_COMPRESSION) < MAX_COMPRESSION
    whole = manifest.get("whole_length") if lowered else None
    priority_sources = frozenset(s.name for s in config.sources if s.priority)
    media = [i for i in items if tier_of(i, priority_sources, config.recap_groups) == MEDIA]

    if old_minutes:
        uncut = build().stats["length"]
        share = 100 * old_minutes * OLD_LINES_PER_MINUTE / uncut if uncut else 100
        keep = round(share) if share < 100 else None
        print(f"this run was sized for {old_minutes:g} minutes: that is keep {keep or 100:g}% of this digest\n")

    def fit(translated=None):
        """The brief, cut to the share of the day when there is one, and the cuts made."""
        if not keep:
            return None, build(translated)
        return plan_cuts(keep, lambda cuts: build(translated, cuts), media, levels, config.recap_groups, whole)

    cuts, _brief = fit()  # what to show decides what to translate; the fit is made again with the translations
    translations: dict = {}
    if config.language and not args.no_translate:
        shown: list[str] = []  # a first pass notes every text the brief shows word for word
        build(lambda text: shown.append(text), cuts)
        cache_path = run / "translations.json"
        cache = {} if args.refresh else translate.load_cache(cache_path)
        with _engine(args, engine, timeout=300) as model:  # a long post's translation takes a while
            done = translate.translate_texts(model, shown, config.language, cache)
        translate.save_cache(cache_path, cache)
        translations = done.translations
        print(_translation_line(done, config.language))
        for failure in done.failed:
            print(f"  not translated: {failure}")
        print()

    cuts, brief = fit(translations.get if translations else None)
    if args.out:
        out = Path(args.out)
    else:
        stamp = brief_stamp(now, window_kind(export_text), config.tz) + (f"-keep{keep:g}" if keep else "")
        out = _unused(digests / f"{stamp}-brief.md")
    out.write_text(brief.markdown, encoding="utf-8")
    fragment = None
    if announced is not None and announced.announced:
        # the brief exists: only now is what it shows marked as said. A fragment that can't be written leaves it all
        # to be said again next time, rather than lost
        try:
            if announced.fragment:
                fragment = readlater_path(out)
                _write_atomic(fragment, "\n".join(announced.fragment) + "\n")
            feeds.commit(args.config, announced)
        except Exception as exc:  # noqa: BLE001
            print(f"feeds: not marked as shown, the next brief shows them again ({type(exc).__name__}: {str(exc)[:120]})")

    s = brief.stats
    print(f"{run.name}: {len(items)} items in the digest, {s['summary_items']} summary items kept, "
          f"{s['dropped_items']} dropped, {s['repeated_items']} repeats dropped, "
          f"{s['trending_items']} trending; "
          f"{s['section_summaries']} section summaries, {s['louder_topics']} louder-than-usual names")
    if s["regular_posts"]:
        print(f"regular posts cited by a summary: {s['regular_posts_cited']} of {s['regular_posts']}; "
              f"posts without any summary (failed or not run): {s['posts_without_summary']}")
    if ads:
        print(f"ads: {len(ads)} hidden, linked at the end of the brief")
    print(f"\nsize: {size_line(s['lines'], s['images'])}")
    if keep:
        if cuts is None:
            print(f"keep {keep:g}%: the whole brief fits, nothing cut")
        else:
            kept = sum(1 for i in media if cuts.keeps_pictures(i))
            print(f"keep {keep:g}%: {kept} of {len(media)} image tweets keep their pictures, "
                  f"{sum(1 for i in media if not cuts.keeps_pictures(i) and cuts.keeps_caption(i))} get a line, "
                  f"the rest a link" + ("; priority tweets as one-liners" if cuts.priority_one_liners else ""))
            if s.get("whole_length") and s["length"] > keep / 100 * s["whole_length"] + 1:
                print(f"  the shortest this digest makes is {100 * s['length'] / s['whole_length']:.0f}% of the day "
                      "(summaries, trending, a line per priority tweet, links for the images)")
    if announced is not None:
        print(f"feeds: {announced.shown} new to read" + (f", {len(announced.fragment)} for Read later in {fragment.name}"
                                                          if fragment else ""))
    print(f"\nwritten to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
