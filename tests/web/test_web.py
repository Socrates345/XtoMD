"""The local page: nothing without the one-time link, nothing from another page, and edits that change one line."""

import os

import pytest

pytest.importorskip("starlette")
pytest.importorskip("jinja2")

from starlette.testclient import TestClient  # noqa: E402

from xmd.core.locks import brief_lock  # noqa: E402
from xmd.feeds.discover import Discovered, NoFeed  # noqa: E402
from xmd.web import app as web_app  # noqa: E402
from xmd.web.app import make_app, schedule_command, until_next  # noqa: E402
from xmd.web.security import Sessions  # noqa: E402
from xmd.web.serve import watch  # noqa: E402
from xmd.web.sources_edit import entries  # noqa: E402

BASE = "http://127.0.0.1:8787"
X_MD = "// mine\r\nalice | name:<b>Al</b>\r\n\r\n## finance | level:high\r\nfrank\r\n"


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(web_app, "read_status", _no_systemctl(web_app.read_status))
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "x.md").write_bytes(X_MD.encode())
    (tmp_path / "sources" / "rss.md").write_text("substack:example\n", encoding="utf-8")
    (tmp_path / "digests").mkdir()
    (tmp_path / ".env").write_text("XMD_TWITTERAPI_KEY=SECRET-VALUE-123\n", encoding="utf-8")
    config = tmp_path / "sources.yaml"
    config.write_text(f"storage: {(tmp_path / 'xmd.db').as_posix()}\ndigest_dir: {(tmp_path / 'digests').as_posix()}\n",
                      encoding="utf-8")
    clock = Clock()
    sessions = Sessions(clock=clock)
    launched = []
    found = {"https://blog.example.org": Discovered("https://blog.example.org/feed.xml", "Example Blog", [])}

    def discover_feed(address, page=""):
        if page:
            return Discovered(address, "A page", [], page=page)
        if address not in found:
            raise NoFeed("no feed found there", [("/Post/", 12)])
        return found[address]

    app = make_app(config, sessions, 8787, launch=lambda argv, log: launched.append(argv), discover_feed=discover_feed)
    client = TestClient(app, base_url=BASE, follow_redirects=False)
    return {"tmp": tmp_path, "client": client, "sessions": sessions, "clock": clock, "launched": launched}


def _no_systemctl(read_status):
    def read(config, run=None):
        return read_status(config, run=lambda *a, **k: (_ for _ in ()).throw(OSError("no systemd here")))
    return read


def _login(world):
    response = world["client"].get(f"/login?token={world['sessions'].token}")
    assert response.status_code == 303 and response.headers["location"] == "/"
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie.replace("Strict", "strict")
    return world["client"]


def _csrf(world):
    return next(iter(world["sessions"].csrf.values()))


def _post(world, action, headers=None, **fields):
    form = {"csrf": _csrf(world), **fields}
    return world["client"].post(f"/do/{action}", data=form, headers={"origin": BASE, **(headers or {})})


def _sha(world, name):
    import hashlib
    return hashlib.sha256((world["tmp"] / "sources" / name).read_bytes()).hexdigest()


def test_nothing_is_shown_without_the_link_and_every_answer_carries_the_headers(world):
    response = world["client"].get("/")
    assert response.status_code == 401 and "alice" not in response.text
    assert "script-src" not in response.headers["content-security-policy"]  # default-src 'none': no script at all
    assert response.headers["content-security-policy"].startswith("default-src 'none'")
    assert response.headers["x-frame-options"] == "DENY" and response.headers["cache-control"] == "no-store"
    # not no-referrer: under it browsers send `Origin: null` on the page's own forms, and every POST is refused
    assert response.headers["referrer-policy"] == "same-origin"
    assert "server" not in response.headers


@pytest.mark.parametrize("host", ["evil.example:8787", "127.0.0.1", "127.0.0.1:80", "localhost.evil.example:8787"])
def test_a_request_for_any_other_host_is_refused(world, host):
    assert world["client"].get("/", headers={"host": host}).status_code == 421


def test_the_link_works_once_and_only_for_ten_minutes(world):
    assert world["client"].get("/login?token=wrong").status_code == 403
    _login(world)
    assert world["client"].get("/").status_code == 200
    assert world["client"].get(f"/login?token={world['sessions'].token}").status_code == 403  # used


def test_an_old_link_is_refused(world):
    world["clock"].now += 601
    assert world["client"].get(f"/login?token={world['sessions'].token}").status_code == 403


def test_the_page_shows_the_lists_escaped_and_whether_keys_are_set_never_what_they_are(world):
    page = _login(world).get("/").text
    assert "@alice" in page and "@frank" in page and "substack:example" in page
    assert "&lt;b&gt;Al&lt;/b&gt;" in page and "<b>Al</b>" not in page
    assert "SECRET-VALUE-123" not in page
    assert "XMD_TWITTERAPI_KEY" in page and "<script" not in page.lower()


@pytest.mark.parametrize("headers, csrf, status", [
    ({"origin": "http://evil.example"}, None, 403),
    ({"origin": "null"}, None, 403),
    ({"sec-fetch-site": "cross-site"}, None, 403),
    ({}, "wrong", 403),
])
def test_a_form_from_anywhere_else_or_without_the_token_changes_nothing(world, headers, csrf, status):
    _login(world)
    before = (world["tmp"] / "sources" / "x.md").read_bytes()
    form = {"csrf": csrf or _csrf(world), "handle": "zed", "group": "", "sha": _sha(world, "x.md")}
    response = world["client"].post("/do/x-add", data=form, headers={"origin": BASE, **headers})
    assert response.status_code == status
    assert (world["tmp"] / "sources" / "x.md").read_bytes() == before


def test_a_post_without_origin_or_referer_is_refused(world):
    _login(world)
    client = world["client"]
    response = client.post("/do/x-add", data={"csrf": _csrf(world), "handle": "zed", "sha": _sha(world, "x.md")})
    assert response.status_code == 403


def test_following_adds_one_line_to_its_group_and_keeps_every_other_byte(world):
    _login(world)
    response = _post(world, "x-add", handle="@zed", group="Finance", sha=_sha(world, "x.md"))
    assert response.status_code == 303 and response.headers["location"] == "/?done=added"
    assert (world["tmp"] / "sources" / "x.md").read_bytes() == (
        "// mine\r\nalice | name:<b>Al</b>\r\n\r\n## finance | level:high\r\nfrank\r\nzed\r\n").encode()
    assert len(list((world["tmp"] / "sources" / ".backup").iterdir())) == 1


@pytest.mark.parametrize("handle", ["", "a b", "x" * 16, "<script>", "alice", "ALICE"])
def test_a_handle_that_is_not_one_or_is_followed_already_is_refused(world, handle):
    _login(world)
    before = (world["tmp"] / "sources" / "x.md").read_bytes()
    response = _post(world, "x-add", handle=handle, group="", sha=_sha(world, "x.md"))
    assert response.status_code == 400
    assert "<script>" not in response.text
    assert (world["tmp"] / "sources" / "x.md").read_bytes() == before


def test_removing_takes_out_that_line_only_if_the_list_is_still_the_one_shown(world):
    _login(world)
    sha = _sha(world, "x.md")
    [_alice, frank] = entries(X_MD.replace("\r\n", "\n"))
    assert _post(world, "x-remove", index=str(frank.index), line="frank", sha="0" * 64).status_code == 409
    assert _post(world, "x-remove", index=str(frank.index), line="alice", sha=sha).status_code == 409
    assert _post(world, "x-remove", index=str(frank.index), line=frank.text, sha=sha).status_code == 303
    assert (world["tmp"] / "sources" / "x.md").read_bytes() == (
        "// mine\r\nalice | name:<b>Al</b>\r\n\r\n## finance | level:high\r\n").encode()


@pytest.mark.skipif(os.name == "nt", reason="no brief lock on Windows (xmd/core/locks.py: no fcntl)")
def test_nothing_is_written_while_a_brief_is_being_made(world):
    _login(world)
    with brief_lock(world["tmp"] / "digests"):
        response = _post(world, "x-add", handle="zed", group="", sha=_sha(world, "x.md"))
        assert response.headers["location"] == "/?done=busy"
        assert _post(world, "run", window="24h").headers["location"] == "/?done=busy"
    assert b"zed" not in (world["tmp"] / "sources" / "x.md").read_bytes()
    assert world["launched"] == []


def test_a_feed_is_found_behind_its_address_and_added_by_its_feed_url(world):
    _login(world)
    assert _post(world, "feed-add", address="https://blog.example.org", group="blogs",
                 sha=_sha(world, "rss.md")).status_code == 303
    assert (world["tmp"] / "sources" / "rss.md").read_text(encoding="utf-8") == (
        "substack:example\n\n## blogs\nhttps://blog.example.org/feed.xml\n")
    response = _post(world, "feed-add", address="https://nothing.example.org", group="", sha=_sha(world, "rss.md"))
    assert response.status_code == 400 and "no feed found there" in response.text and "/Post/" in response.text
    assert _post(world, "feed-add", address="https://nothing.example.org/", page="/Post/", group="",
                 sha=_sha(world, "rss.md")).status_code == 303
    assert (world["tmp"] / "sources" / "rss.md").read_text(encoding="utf-8").startswith(
        "substack:example\nhttps://nothing.example.org/ | page:/Post/\n")  # no group: before the first one
    assert _post(world, "feed-add", address="https://x.example.org/", page="no path", group="",
                 sha=_sha(world, "rss.md")).status_code == 400


def test_a_youtube_channel_is_followed_by_its_at_name_in_yt_md(world):
    _login(world)
    yt = world["tmp"] / "sources" / "yt.md"
    assert _post(world, "yt-add", channel="some_channel", group="ai", sha="").status_code == 303  # no yt.md yet
    assert _post(world, "yt-add", channel="https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv", group="",
                 sha=_sha(world, "yt.md")).status_code == 303
    assert yt.read_text(encoding="utf-8") == "youtube:UCabcdefghijklmnopqrstuv\n## ai\n@some_channel\n"
    page = world["client"].get("/").text
    assert "@some_channel" in page and 'action="/do/yt-remove"' in page
    assert "<summary>YouTube " in page and "<summary>Ai " in page  # the ungrouped channel folds too
    for typed in ("@some_channel", "https://evil.example/@x", "@a"):
        assert _post(world, "yt-add", channel=typed, group="", sha=_sha(world, "yt.md")).status_code == 400
    assert _post(world, "yt-remove", index="2", line="@some_channel", sha=_sha(world, "yt.md")).status_code == 303
    assert "@some_channel" not in yt.read_text(encoding="utf-8")


@pytest.mark.skipif(os.name == "nt", reason="Run now is refused on Windows: brief.sh needs bash")
def test_run_now_starts_the_brief_script_and_only_with_a_known_window(world):
    _login(world)
    assert _post(world, "run", window="24h").headers["location"] == "/?done=run"
    assert world["launched"][0][0] == "bash" and world["launched"][0][1:] == [
        str(web_app.REPO / "deploy" / "brief.sh"), "24h"]
    assert _post(world, "run", window="24h; rm -rf /").status_code == 400
    assert len(world["launched"]) == 1


def test_a_body_over_64_kb_is_refused(world):
    _login(world)
    response = _post(world, "x-add", handle="zed", group="x" * 70_000, sha="")
    assert response.status_code == 413


@pytest.mark.parametrize("at, shown", [("07:30", True), ("24:00", False), ("7:30", False), ("07:30;reboot", False)])
def test_the_schedule_command_is_shown_only_for_a_real_time(world, at, shown):
    page = _login(world).get(f"/?at={at}").text
    assert ("OnCalendar=*-*-* 07:30:00" in page) is shown
    assert "reboot" not in page


def test_the_schedule_command_takes_only_a_time_and_a_zone():
    assert schedule_command("18:00", "Europe/Paris").startswith(
        "sudo sed -i 's|^OnCalendar=.*|OnCalendar=*-*-* 18:00:00 Europe/Paris|' /etc/systemd/system/xmd-brief.timer")
    assert schedule_command("18:00", "Europe/Paris' ; rm") == ""


# --- the laptop's view of the VPS (xmd serve, unless --local): its state, read-only

class FakeRemote:
    """xmd/web/remote.py's Remote, answering from a Status made here instead of over ssh."""

    def __init__(self, answers):
        import threading
        from datetime import datetime, timezone
        self.host = "xmd-vps-status"
        self.answers = list(answers)  # a Status, or the error a refresh meets
        self.snapshot = self.made_at = self.loaded_at = None
        self.error = ""
        self.ready = threading.Event()
        self.asked = 0
        self.at = datetime(2026, 12, 15, 18, 0, tzinfo=timezone.utc)

    def refresh(self):
        self.asked += 1
        answer = self.answers.pop(0)
        self.ready.set()
        if isinstance(answer, str):
            self.error = answer
            return False
        self.snapshot, self.made_at, self.loaded_at, self.error = answer, self.at, self.at, ""
        return True


def _vps_status(tmp_path, next_run="Tue 2026-12-16 18:00:00 CET"):
    from xmd.web.sources_edit import Listing
    from xmd.web.status import Status
    return Status(x_list=Listing(tmp_path / "x.md", "## vps\nvicky\nvlad\nvera\n", "\n", False, "ab" * 32),
                  feed_list=Listing(tmp_path / "rss.md", "", "\n", False, ""), x_fetched_at="2026-12-15 17:58",
                  next_run=next_run, keys={"XMD_TWEETAPI_KEY": True})


@pytest.fixture
def vps(world):
    remote = FakeRemote([_vps_status(world["tmp"]), "could not reach the VPS as xmd-vps-status: timed out",
                         _vps_status(world["tmp"], "Wed 2026-12-17 18:00:00 CET")])
    remote.refresh()  # as serve() does on start
    launched = []
    app = make_app(world["tmp"] / "sources.yaml", world["sessions"], 8787, launch=lambda argv, log: launched.append(argv),
                   remote=remote)
    client = TestClient(app, base_url=BASE, follow_redirects=False)
    return {**world, "client": client, "remote": remote, "launched": launched}


def test_the_vps_page_shows_the_vps_state_not_this_machines(vps):
    page = _login(vps).get("/").text
    assert "@vicky" in page and "Following (3)" in page and "Tue 2026-12-16 18:00:00 CET" in page
    assert "2026-12-15 17:58" in page and "xmd-vps-status" in page and "Read-only" in page
    assert "@alice" not in page  # this machine's x.md


def test_the_vps_page_has_no_form_that_changes_anything(vps):
    page = _login(vps).get("/").text
    for action in ("x-add", "x-remove", "feed-add", "feed-remove", "yt-add", "yt-remove", "run", "fetch-feeds"):
        assert f'action="/do/{action}"' not in page
    assert 'action="/do/refresh"' in page and "Show the command" not in page


@pytest.mark.parametrize("action, fields", [
    ("x-add", {"handle": "zed", "group": ""}),
    ("x-remove", {"index": "1", "line": "alice | name:<b>Al</b>\r"}),
    ("feed-add", {"address": "https://blog.example.org"}),
    ("yt-add", {"channel": "@some_channel"}),
    ("run", {"window": "24h"}),
    ("fetch-feeds", {}),
])
def test_the_vps_page_refuses_every_change_even_posted_by_hand(vps, action, fields):
    _login(vps)
    before = (vps["tmp"] / "sources" / "x.md").read_bytes()
    response = _post(vps, action, sha=_sha(vps, "x.md"), **fields)
    assert response.status_code == 403 and "changes nothing there" in response.text
    assert (vps["tmp"] / "sources" / "x.md").read_bytes() == before and vps["launched"] == []


def test_refresh_asks_the_vps_again_and_a_failure_keeps_the_last_answer(vps):
    _login(vps)
    assert _post(vps, "refresh").headers["location"] == "/"  # the second answer is a failure
    page = vps["client"].get("/").text
    assert "Refresh failed: could not reach the VPS" in page and "@vicky" in page and "the last answer" in page
    assert _post(vps, "refresh").headers["location"] == "/?done=refreshed"
    page = vps["client"].get("/?done=refreshed").text
    assert "Wed 2026-12-17" in page and "Refresh failed" not in page and "Refreshed." in page
    assert vps["remote"].asked == 3


def test_refresh_needs_the_pages_token_like_any_form(vps):
    _login(vps)
    response = vps["client"].post("/do/refresh", data={"csrf": "wrong"}, headers={"origin": BASE})
    assert response.status_code == 403 and vps["remote"].asked == 1


def test_viewing_the_vps_page_never_asks_the_vps(vps):
    client = _login(vps)
    for _ in range(3):
        client.get("/")
    assert vps["remote"].asked == 1


def test_a_vps_never_reached_shows_why_and_nothing_else(world):
    remote = FakeRemote(["could not reach the VPS as xmd-vps-status: Permission denied (publickey)."])
    remote.refresh()
    client = TestClient(make_app(world["tmp"] / "sources.yaml", world["sessions"], 8787, remote=remote),
                        base_url=BASE, follow_redirects=False)
    page = _login({**world, "client": client}).get("/").text
    assert "Permission denied (publickey)" in page and "@alice" not in page and "Following" not in page
    assert "step 3.7" in page and "xmd serve --local" in page


def test_the_local_page_says_it_shows_this_machine_and_where_the_vps_is(world):
    page = _login(world).get("/").text
    assert "This machine" in page and "without --local shows the VPS" in page and 'action="/do/refresh"' in page
    assert _post(world, "refresh").headers["location"] == "/?done=refreshed"


class FakeServer:
    should_exit = False


@pytest.mark.parametrize("ppid, elapsed, idle, why", [
    (2, 10, 10, "its parent went away"),
    (1, 4 * 3600 + 1, 10, "4 hours open"),
    (1, 3600, 30 * 60 + 1, "30 minutes unused"),
])
def test_the_ui_stops_by_itself(ppid, elapsed, idle, why):
    clock = Clock()
    sessions = Sessions(clock=clock)
    clock.now += elapsed
    sessions.last_seen = clock.now - idle
    server = FakeServer()
    assert watch(server, sessions, parent=1, started=1000.0, clock=clock, sleep=lambda s: None,
                 getppid=lambda: ppid) == why
    assert server.should_exit


def test_the_latest_brief_is_read_on_its_own_page_its_markup_kept_and_nothing_it_holds_run(world):
    assert world["client"].get("/brief").status_code == 401  # not logged in
    client = _login(world)
    assert client.get("/brief").status_code == 404  # no brief yet
    (world["tmp"] / "digests" / "2026-12-16-6pm-24h-brief.md").write_text(
        '# Brief\n\n**12 posts**\n\n<a id="Top news"></a>\n## Top news\n\n- [a post](https://x.com/a/status/1)'
        " <script>alert(1)</script> [bad](javascript:alert(1))\n", encoding="utf-8")
    assert 'href="/brief/x"' in client.get("/").text
    page = client.get("/brief").text
    assert "<h2>Top news</h2>" in page and '<a id="Top news"></a>' in page
    assert 'href="https://x.com/a/status/1"' in page and "<strong>12 posts</strong>" in page
    assert "<script>" not in page and "&lt;script&gt;" in page and "javascript:" not in page


def test_the_feeds_and_youtube_briefs_are_read_on_pages_of_their_own(world):
    client = _login(world)
    assert client.get("/brief/feeds").status_code == 404 and client.get("/brief/other").status_code == 404
    digests = world["tmp"] / "digests"
    (digests / "2026-12-16-6pm-24h-brief.md").write_text("# X brief\n\n**12 posts**\n", encoding="utf-8")
    (digests / "2026-12-16-6pm-feeds-brief.md").write_text(
        "# Feeds brief — 2026-12-16\n\n**1 new from 1 feed**\n\n## 📰 New to read — 1\n\n- [A post](https://blog.example.org/a)\n",
        encoding="utf-8")
    home = client.get("/").text
    assert 'href="/brief/x"' in home and 'href="/brief/feeds"' in home and 'href="/brief/youtube"' not in home
    assert "1 new from 1 feed" in home and "YouTube brief" in home
    page = client.get("/brief/feeds").text
    assert "Feeds brief" in page and 'href="https://blog.example.org/a"' in page
    assert "12 posts" in client.get("/brief").text  # /brief is still the X brief


def test_a_feed_without_a_group_is_listed_under_its_kind(world):
    page = _login(world).get("/").text
    assert "<summary>Substack " in page  # rss.md's substack:example has no `## group`


def test_the_corner_shows_the_clock_of_the_machine_whose_state_is_shown(world):
    assert "🕒 " in _login(world).get("/").text


def test_the_next_brief_tile_counts_down_from_the_latest_brief():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    paris = ZoneInfo("Europe/Paris")
    now = datetime(2026, 12, 16, 15, 20, tzinfo=paris)
    assert until_next("2026-12-16 18:00", "2026-12-15 18:14", paris, now) == {"left": "2 h 40", "pct": 89}
    assert until_next("2026-12-16 15:45", "", paris, now) == {"left": "25 min", "pct": None}
    assert until_next("Tue 2026-12-16 18:00:00 CET", "2026-12-15 18:14", paris, now) == {}  # a VPS's raw text
    assert until_next("2026-12-16 15:00", "2026-12-15 18:14", paris, now) == {}  # already past
    assert until_next("", "", paris, now) == {}
