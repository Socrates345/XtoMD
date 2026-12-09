"""The local page: nothing without the one-time link, nothing from another page, and edits that change one line."""

import pytest

pytest.importorskip("starlette")
pytest.importorskip("jinja2")

from starlette.testclient import TestClient  # noqa: E402

from xmd.core.locks import brief_lock  # noqa: E402
from xmd.feeds.discover import Discovered, NoFeed  # noqa: E402
from xmd.web import app as web_app  # noqa: E402
from xmd.web.app import make_app, schedule_command  # noqa: E402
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
