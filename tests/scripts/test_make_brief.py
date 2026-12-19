import json
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))  # make_brief imports its sibling scripts by name

import make_brief  # noqa: E402
from xmd.core.config import Config, Source  # noqa: E402
from xmd.summary.engine import EngineError  # noqa: E402

BEFORE, DIGESTED = "2026-09-20T10:00:00+00:00", "2026-09-21T10:00:00+00:00"  # the since-run cursor, and where a digest puts it


class World:
    """Stands in for LM Studio, the fetch, the digest and the two scripts, and records what make_brief asks of each."""

    def __init__(self, monkeypatch, tmp_path):
        self.calls: list[tuple] = []
        self.models = ["qwen/qwen3.5-9b", "other/model"]
        self.down_polls = 0  # looks at the server that fail before it answers
        self.warmup_error = ""
        self.warmup_status: int | None = None  # the HTTP status the warm-up call is refused with
        self.warmup_unanswered = 0  # warm-up calls the server leaves without an answer before it takes one
        self.warmup_asks = 0
        self.digests = tmp_path / "digests"
        self.export: Path | None = self.digests / ".export" / "2026-09-21-1000.txt"
        self.run_code = 0
        self.assemble_code = 0
        self.writes_run = True
        self.cursor_during_run: str | None = None  # where the since-run cursor was while the model was at work
        self.runs_made = 0
        self.warmup_extra_body: dict | None = None  # what the warm-up call was told to add to its request
        for var in ("XMD_LLM_BASE_URL", "XMD_LLM_MODEL", "XMD_LLM_EXTRA_BODY"):  # the tester's own, if any
            monkeypatch.delenv(var, raising=False)
        config = self.config = Config(sources=[Source(name="@alice", type="twitterapi", handle="alice")], x_api_key="k",
                                      storage=tmp_path / "t.db", digest_dir=self.digests)
        monkeypatch.setattr(make_brief, "load_config", lambda path: config)
        monkeypatch.setattr(make_brief, "list_models", self._list_models)
        monkeypatch.setattr(make_brief, "Engine", self._engine)
        monkeypatch.setattr(make_brief.cli, "main", lambda argv: self.calls.append(("fetch", argv)))
        monkeypatch.setattr(make_brief.cli, "run_digest", self._digest)
        monkeypatch.setattr(make_brief.run_system, "main", self._run_system)
        monkeypatch.setattr(make_brief.assemble_brief, "main", self._assemble)
        monkeypatch.setattr(make_brief, "POLL_SECONDS", 0)
        self.feeds_listed = False  # no sources/rss.md, unless a test lists feeds
        self.feeds_error: Exception | None = None
        monkeypatch.setattr(make_brief, "feeds", SimpleNamespace(listed=lambda path: self.feeds_listed,
                                                                 update=self._feeds_update))
        monkeypatch.setattr(make_brief, "feed_briefs", SimpleNamespace(write_briefs=self._feed_briefs))

    def _feed_briefs(self, path, sum_up=None):
        self.calls.append(("feed-briefs", path))
        done = SimpleNamespace(line=lambda: "feeds: 3 new in 2026-09-21-10am-rss-brief.md")
        return [done], []

    def _feeds_update(self, path):
        self.calls.append(("feeds", path))
        if self.feeds_error:
            raise self.feeds_error
        return SimpleNamespace(line=lambda: "feeds: 2 listed, 2 asked (1 unchanged), 3 new post(s)", failed=[])

    def _list_models(self, base_url, api_key):
        if self.down_polls:
            self.down_polls -= 1
            raise EngineError("connection refused")
        return self.models

    def _engine(self, model, base_url, api_key, timeout, extra_body=None):
        world = self
        world.warmup_extra_body = extra_body

        class Engine:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def complete(self, system, user, max_tokens):
                world.warmup_asks += 1
                if world.warmup_unanswered:
                    world.warmup_unanswered -= 1
                    raise EngineError("ReadTimeout: The read operation timed out") from httpx.ReadTimeout("timed out")
                if world.warmup_error:
                    raise EngineError(world.warmup_error, status=world.warmup_status)
                world.calls.append(("warm-up", model))
                return SimpleNamespace(seconds=0.1)

        return Engine()

    def _digest(self, config, window, full=False, quick=False):
        self.calls.append(("digest", window, full, quick))
        make_brief.cli.set_digest_cursor(config, DIGESTED)  # as every digest does, an empty one too
        return self.export

    def _run_system(self, argv):
        self.calls.append(("run_system", argv))
        self.cursor_during_run = self.cursor
        if self.writes_run:
            self.runs_made += 1
            run = self.digests / ".runs" / f"run-{self.runs_made}"
            run.mkdir(parents=True)
            (run / "run.json").write_text("{}", encoding="utf-8")
        return self.run_code

    def _assemble(self, argv):
        self.calls.append(("assemble", argv))
        return self.assemble_code

    @property
    def cursor(self) -> str | None:
        return make_brief.cli.digest_cursor(self.config)

    @property
    def steps(self) -> list[str]:
        return [c[0] for c in self.calls]

    def call(self, name: str) -> tuple:
        return next(c for c in self.calls if c[0] == name)


def _after(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_the_whole_workflow_runs_in_order_and_briefs_the_digest_it_just_made(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    (world.digests / ".runs" / "zzz-old-run").mkdir(parents=True)
    (world.digests / ".runs" / "zzz-old-run" / "run.json").write_text("{}", encoding="utf-8")

    assert make_brief.main(["--24h"]) == 0

    assert world.steps == ["warm-up", "fetch", "digest", "run_system", "assemble"]
    run_argv = world.call("run_system")[1]
    assert _after(run_argv, "--export") == str(world.export)  # this digest's export, not merely the newest one
    assert _after(run_argv, "--model") == "qwen/qwen3.5-9b"
    assert _after(world.call("assemble")[1], "--run") == "run-1"  # the run just made, not the older one


@pytest.mark.parametrize("env, flag, expected", [
    (None, None, None),  # no key anywhere: none is passed on
    ("from-env", None, "from-env"),  # a key typed on the command line stays in shell history: the environment will do
    ("from-env", "from-flag", "from-flag"),  # but the flag wins when it is given
])
def test_the_llm_key_comes_from_the_flag_else_the_environment_else_nowhere(monkeypatch, tmp_path, env, flag, expected):
    if env is None:
        monkeypatch.delenv("XMD_LLM_API_KEY", raising=False)
    else:
        monkeypatch.setenv("XMD_LLM_API_KEY", env)
    world = World(monkeypatch, tmp_path)

    make_brief.main(["--24h", *(["--api-key", flag] if flag else [])])

    run_argv = world.call("run_system")[1]
    assert (_after(run_argv, "--api-key") if "--api-key" in run_argv else None) == expected


def test_it_says_what_to_open_waits_and_carries_on_by_itself_once_the_server_is_up(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.down_polls = 3

    assert make_brief.main(["--24h"]) == 0

    out = capsys.readouterr().out
    assert "Open LM Studio and start its server" in out and "carry on by myself" in out
    assert world.steps[0] == "warm-up" and world.steps[-1] == "assemble"  # nothing before the server answered


def test_it_says_nothing_about_LM_Studio_when_the_server_is_already_up(monkeypatch, tmp_path, capsys):
    World(monkeypatch, tmp_path)

    make_brief.main(["--24h"])

    assert "Open LM Studio" not in capsys.readouterr().out


def test_it_gives_up_without_fetching_when_the_server_never_comes_up(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.down_polls = 10**9

    assert make_brief.main(["--24h", "--wait", "0.05"]) == 1
    assert world.calls == []  # no fetch, no digest: the window is not used up
    assert "Open LM Studio" in capsys.readouterr().out

    assert make_brief.main(["--24h", "--wait", "0"]) == 1  # 0: no waiting at all
    assert world.calls == []


VENICE = "https://api.venice.ai/api/v1"
NO_THINKING = {"venice_parameters": {"disable_thinking": True}}


def test_a_server_elsewhere_that_is_down_is_not_waited_for_and_nobody_is_told_to_open_LM_Studio(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.down_polls = 5

    assert make_brief.main(["--24h", "--base-url", VENICE]) == 1  # the default --wait is 900 s

    assert world.calls == [] and world.down_polls == 4  # one look, no fetch
    out = capsys.readouterr().out
    assert "cannot reach the server" in out and "LM Studio" not in out


def test_the_environment_names_the_server_the_model_and_the_extra_body_and_a_flag_wins(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    monkeypatch.setenv("XMD_LLM_BASE_URL", VENICE)
    monkeypatch.setenv("XMD_LLM_MODEL", "other/model")
    monkeypatch.setenv("XMD_LLM_EXTRA_BODY", json.dumps(NO_THINKING))

    assert make_brief.main(["--24h"]) == 0

    run_argv = world.call("run_system")[1]
    assert _after(run_argv, "--base-url") == VENICE and _after(run_argv, "--model") == "other/model"
    assert json.loads(_after(run_argv, "--extra-body")) == NO_THINKING  # run_system records it for the assembly
    assert world.warmup_extra_body == NO_THINKING  # a model that thinks would fail the warm-up without it

    make_brief.main(["--24h", "--model", "qwen/qwen3.5-9b", "--extra-body", '{"reasoning_effort": "none"}'])
    run_argv = [c for c in world.calls if c[0] == "run_system"][-1][1]
    assert _after(run_argv, "--model") == "qwen/qwen3.5-9b"
    assert json.loads(_after(run_argv, "--extra-body")) == {"reasoning_effort": "none"}


def test_without_an_extra_body_none_is_passed_on(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)

    make_brief.main(["--24h"])

    assert "--extra-body" not in world.call("run_system")[1] and not world.warmup_extra_body


@pytest.mark.parametrize("text", ["{not json", '["a", "list"]'])
def test_an_extra_body_that_is_not_a_json_object_stops_before_anything_starts(monkeypatch, tmp_path, capsys, text):
    world = World(monkeypatch, tmp_path)

    with pytest.raises(SystemExit) as stop:
        make_brief.main(["--24h", "--extra-body", text])

    assert stop.value.code == 2 and world.calls == []
    assert "--extra-body" in capsys.readouterr().err


def test_a_model_name_that_fits_several_stops_before_anything_is_fetched(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.models = ["qwen/qwen3.5-9b", "qwen/qwen3.5-27b"]

    assert make_brief.main(["--24h", "--model", "qwen"]) == 2
    assert world.calls == []
    assert "fits 2 models" in capsys.readouterr().out


def test_a_model_the_server_does_not_offer_stops_before_anything_is_fetched(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.models = ["only/model"]

    assert make_brief.main(["--24h"]) == 2
    out = capsys.readouterr().out
    assert world.calls == []
    assert "qwen/qwen3.5-9b" in out and "only/model" in out  # what was wanted, and what is on offer
    assert "no model on the server fits 'qwen/qwen3.5-9b'" in out.splitlines()[-1]  # last: `journalctl -e` shows it


def test_a_hosted_model_that_is_gone_says_which_setting_to_change(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.models = ["e2ee-glm-5-3-flash", "hy4-preview"]

    assert make_brief.main(["--24h", "--base-url", VENICE, "--model", "qwen3-5-35b-a3b"]) == 2
    last = capsys.readouterr().out.splitlines()[-1]
    assert world.calls == []
    assert "'qwen3-5-35b-a3b'" in last and "XMD_LLM_MODEL in .env" in last and "LM Studio" not in last


def test_a_model_that_does_not_answer_stops_before_anything_is_fetched(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.warmup_error = "spent its tokens thinking"

    assert make_brief.main(["--24h"]) == 1
    assert world.calls == []
    out = capsys.readouterr().out
    assert "spent its tokens thinking" in out and "Thinking must be off" in out


def test_a_key_over_its_spending_limit_is_reported_as_that_and_not_as_a_thinking_model(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.warmup_error, world.warmup_status = "HTTP 402: spend limit exceeded", 402

    assert make_brief.main(["--24h", "--base-url", "https://api.example.com/v1"]) == 1
    assert world.calls == []  # nothing fetched: the window is still there for the next run
    out = capsys.readouterr().out
    assert "HTTP 402" in out and "spending limit" in out and "Thinking" not in out
    assert world.warmup_asks == 1  # the server answered: asking again would get the same refusal


def test_a_warm_up_the_server_leaves_unanswered_is_asked_again_and_the_brief_is_made(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.warmup_unanswered = 1

    assert make_brief.main(["--24h", "--base-url", "https://api.example.com/v1"]) == 0
    assert world.warmup_asks == 2
    assert world.steps == ["warm-up", "fetch", "digest", "run_system", "assemble"]
    assert "did not answer (ReadTimeout" in capsys.readouterr().out


def test_a_server_that_leaves_the_second_try_unanswered_too_stops_before_anything_is_fetched(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.warmup_unanswered = 5

    assert make_brief.main(["--24h", "--base-url", "https://api.example.com/v1"]) == 1
    assert world.warmup_asks == 2 and world.calls == []
    assert "nothing was fetched" in capsys.readouterr().out


def test_nothing_new_in_the_window_makes_no_brief(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    world.export = None

    assert make_brief.main(["--24h"]) == 0
    assert world.steps == ["warm-up", "fetch", "digest"]


def test_no_fetch_skips_only_the_fetch(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)

    assert make_brief.main(["--24h", "--no-fetch"]) == 0
    assert world.steps == ["warm-up", "digest", "run_system", "assemble"]


def test_a_model_step_that_never_ran_is_not_assembled_and_the_retry_is_explained(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.writes_run, world.run_code = False, 1

    assert make_brief.main(["--24h"]) == 1
    assert "assemble" not in world.steps  # the newest run would be an old one
    out = capsys.readouterr().out
    assert "run_system.py --model qwen/qwen3.5-9b" in out and "assemble_brief.py" in out


@pytest.mark.parametrize("window", ["--24h", "--since-last-run"])
def test_the_since_run_cursor_moves_to_the_digest_only_once_its_brief_is_written(monkeypatch, tmp_path, window):
    world = World(monkeypatch, tmp_path)
    make_brief.cli.set_digest_cursor(world.config, BEFORE)

    assert make_brief.main([window]) == 0
    assert world.cursor_during_run == BEFORE  # a run cut short here would leave it there
    assert world.cursor == DIGESTED


@pytest.mark.parametrize("stops_at", ["summarize", "assemble"])
def test_a_run_that_stops_before_its_brief_leaves_its_posts_to_the_next_since_run_brief(monkeypatch, tmp_path, stops_at):
    world = World(monkeypatch, tmp_path)
    make_brief.cli.set_digest_cursor(world.config, BEFORE)
    if stops_at == "summarize":
        world.writes_run, world.run_code = False, 1
    else:
        world.assemble_code = 1

    assert make_brief.main(["--24h"]) == 1
    assert world.cursor == BEFORE


def test_an_empty_window_has_no_brief_to_wait_for_and_the_cursor_moves(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    make_brief.cli.set_digest_cursor(world.config, BEFORE)
    world.export = None

    assert make_brief.main(["--since-last-run"]) == 0
    assert world.cursor == DIGESTED


def test_failed_chunks_still_get_a_brief_but_the_exit_code_says_so(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    world.run_code = 1

    assert make_brief.main(["--24h"]) == 1
    assert world.steps[-1] == "assemble"


def test_the_digests_and_the_share_kept_are_passed_on(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)

    make_brief.main(["--24h", "--full", "--quick", "--keep", "30%"])

    assert world.call("digest") == ("digest", "24h", True, True)
    assert _after(world.call("run_system")[1], "--keep") == "30"


def test_each_window_flag_picks_its_window_for_the_digest(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)

    make_brief.main(["--since-last-run"])
    make_brief.main(["--24h"])

    assert [c[1] for c in world.calls if c[0] == "digest"] == ["since-run", "24h"]


def test_the_window_must_be_chosen_and_only_one_of_them_and_nothing_starts_without_it(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)

    for argv in ([], ["--no-fetch"], ["--24h", "--since-last-run"]):
        with pytest.raises(SystemExit) as stop:
            make_brief.main(argv)
        assert stop.value.code == 2  # argparse's usage error

    assert world.calls == []  # not even the LM Studio check
    assert "one of the arguments --since-last-run --24h is required" in capsys.readouterr().err


def test_the_digest_step_says_which_window_it_covers(monkeypatch, tmp_path, capsys):
    World(monkeypatch, tmp_path)

    make_brief.main(["--since-last-run"])
    assert "only what is new since your last digest" in capsys.readouterr().out
    make_brief.main(["--24h"])
    assert "everything from the last 24 hours" in capsys.readouterr().out


def test_without_a_share_kept_the_size_is_left_to_run_system(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)

    make_brief.main(["--24h"])

    assert "--keep" not in world.call("run_system")[1] and "--compression" not in world.call("run_system")[1]


def test_the_feeds_and_their_briefs_come_first_when_rss_md_lists_any(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.feeds_listed = True

    assert make_brief.main(["--24h"]) == 0
    assert world.steps == ["feeds", "feed-briefs", "warm-up", "fetch", "digest", "run_system", "assemble"]
    out = capsys.readouterr().out
    assert "3 new post(s)" in out and "3 new in 2026-09-21-10am-rss-brief.md" in out
    world.calls.clear()
    assert make_brief.main(["--24h", "--no-fetch"]) == 0
    assert "feeds" not in world.steps and "feed-briefs" in world.steps  # written from what was fetched before


def test_the_feeds_briefs_are_written_even_when_the_model_is_down(monkeypatch, tmp_path):
    world = World(monkeypatch, tmp_path)
    world.feeds_listed = True
    world.down_polls = 10**6

    assert make_brief.main(["--24h", "--wait", "0"]) == 1
    assert world.steps[:2] == ["feeds", "feed-briefs"] and "fetch" not in world.steps


def test_feeds_that_fail_altogether_never_stop_the_brief(monkeypatch, tmp_path, capsys):
    world = World(monkeypatch, tmp_path)
    world.feeds_listed = True
    world.feeds_error = RuntimeError("database is locked")

    assert make_brief.main(["--24h"]) == 0
    assert world.steps == ["feeds", "warm-up", "fetch", "digest", "run_system", "assemble"]
    assert "feeds: no RSS brief this time (RuntimeError: database is locked)" in capsys.readouterr().out
