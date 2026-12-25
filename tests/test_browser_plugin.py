"""The browser plugin: what runs by itself, what asks, and what never happens."""

import asyncio
import hashlib
import json
import sqlite3
import sys

import pytest

from colleo import browser
from colleo.browser import install, rules, signins, tool
from colleo.browser.rules import Refused

BUTTON = {"tag": "button", "type": "button", "name": "", "form": None}
SHOP = "https://shop.example/cart"


def form(**k):
    return {"method": "", "fields": 3, "search": False, "password": False, "send": "OK", "submits": True} | k


@pytest.mark.parametrize(
    "facts",
    [
        BUTTON | {"name": "Send order"},
        BUTTON | {"name": "Buy now"},
        BUTTON | {"name": "删除"},
        BUTTON | {"name": "OK", "dialog": "Delete report 12? This cannot be undone."},
        BUTTON | {"id": "del", "class": "icon-trash"},
        BUTTON | {"name": "OK", "form": form(method="post", fields=1)},
        BUTTON | {"name": "Done", "form": form()},
        {"tag": "a", "name": "Delete account", "href": "https://shop.example/delete"},
    ],
)
def test_a_step_that_lasts_asks(facts):
    assert rules.asks_click(facts, SHOP)
    assert not rules.asks_click(facts, "http://localhost:3000/")  # the user's own work in progress


@pytest.mark.parametrize(
    "facts",
    [
        BUTTON | {"name": "Show more"},
        BUTTON | {"name": "Search", "form": form(method="post")},
        BUTTON | {"name": "", "class": "chevron-down"},
        BUTTON | {"name": "Cancel", "dialog": "Delete report 12?"},
        BUTTON | {"name": "Go!", "form": form(fields=1)},
        {"tag": "a", "name": "How to send money abroad without paying too much", "href": "https://x.example/a"},
    ],
)
def test_an_ordinary_step_does_not_ask(facts):
    assert not rules.asks_click(facts, SHOP)


def test_return_is_judged_by_what_has_the_focus():
    box = {"tag": "input", "type": "text", "name": "", "form": form(submits=False, send="Place order")}
    assert rules.asks_key("Enter", box, SHOP)
    assert not rules.asks_key("Tab", box, SHOP)
    assert not rules.asks_key("Enter", box | {"form": form(submits=False, search=True)}, SHOP)
    assert rules.asks_key("Enter", {"tag": "div", "editable": True}, SHOP)  # a chat box
    assert not rules.asks_key("Shift+Enter", {"tag": "textarea"}, SHOP)
    assert rules.asks_key("Space", BUTTON | {"name": "Delete account"}, SHOP)
    assert rules.asks_key("Enter", {"tag": "iframe", "inframe": True}, SHOP)


@pytest.mark.parametrize(
    "facts",
    [
        {"type": "password"},
        {"type": "file"},
        {"type": "text", "autocomplete": "cc-number"},
        {"type": "text", "label": "CVV"},
    ],
)
def test_secrets_are_never_filled_in(facts):
    with pytest.raises(Refused):
        rules.refuse_fill(facts)


@pytest.mark.parametrize(
    "text",
    ["file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "data:text/html,x", "--port", "127.0.0.1:8765",
     "http://0.0.0.0:8765/", "http://[::1]:4999/", "http://user:pw@example.com/"],
)  # fmt: skip
def test_only_web_addresses_open(text):
    with pytest.raises(Refused):
        rules.address(text, frozenset({8765, 4999}))


def test_addresses():
    assert rules.address("example.com/a") == "https://example.com/a"
    assert rules.address("localhost:3000") == "http://localhost:3000"


# ------------------------------------------------------------------ the tool
class FakeBrowser:
    """Answers like the framework and keeps what reached it."""

    def __init__(self, facts=None, url=SHOP, which=browser.OWN):
        self.facts, self.at, self.ran, self._which = facts or BUTTON, url, [], which
        self.lock, self.out = asyncio.Lock(), set()

        async def nothing():
            return None

        self._stage = tool.Stage(lambda: None, nothing)

    def stage(self, session):
        return self._stage

    def step(self, session):
        return self.lock

    def core(self, session):
        return browser.CHROMIUM

    async def to_ardia(self, session):
        self.out.add(session)
        return "moved"

    async def from_ardia(self, session):
        self.out.discard(session)
        return "back"

    def which(self):
        return self._which

    def closed_ports(self):
        return frozenset({8765})

    async def command(self, session, *argv, **_):
        self.ran.append(argv)
        return "ok"

    async def data(self, session, *argv, **_):
        if argv[:2] == ("get", "url"):
            return {"url": self.at}
        if argv[:2] == ("tab", "list"):
            return {"tabs": [{"tabId": "t1", "openedBySession": True}, {"tabId": "t2", "openedBySession": False}]}
        return {"facts": self.facts}

    def busy(self):
        import contextlib

        return contextlib.nullcontext()


def web(b, answer=False, **k):
    asked = []

    async def ask(what):
        asked.append(what)
        return answer

    return tool.Web(b, "t", ask, **k), asked


def run(w, *steps):
    return asyncio.run(w.run(list(steps)))["text"]


def test_a_denied_click_never_reaches_the_page_and_ends_the_call():
    b = FakeBrowser(BUTTON | {"name": "Buy now"})
    w, asked = web(b)
    said = run(w, "click @e5", "click @e6")
    assert asked == ["Click 'Buy now' on shop.example"]
    assert b.ran == [] and "user said no" in said and "did not run" in said


def test_an_allowed_click_runs():
    b = FakeBrowser(BUTTON | {"name": "Buy now"})
    run(web(b, answer=True)[0], "click @e5")
    assert b.ran == [("click", "@e5")]


@pytest.mark.parametrize(
    "step",
    ["eval document.cookie", "script x", "cdp Page.navigate", "cookies", "state save /tmp/x", "upload @e1 /etc/passwd",
     "click @e5 --json", "click button", "click --port", "press --help", "find --help", "tab new", "open -h",
     'choose @e5 "--index"', "read --data", ""],
)  # fmt: skip
def test_nothing_else_of_the_framework_is_reachable(step):
    b = FakeBrowser()
    assert "was not done" in run(web(b, answer=True)[0], step)
    assert b.ran == []


def test_text_that_looks_like_an_option_stays_text():
    b = FakeBrowser({"tag": "input", "type": "text"})
    run(web(b)[0], 'fill @e2 "--port 1"')
    assert b.ran == [("fill", "@e2", " --port 1")]


def test_a_dry_run_only_reads():
    b = FakeBrowser()
    w, _ = web(b, answer=True, only_read=True)
    assert "dry run" in run(w, "click @e1") and "dry run" in run(w, "press Tab")
    assert run(w, "read example.com") == "ok"


def test_the_users_own_tabs_in_ardia_are_left_alone():
    b = FakeBrowser(which=browser.ARDIA)
    w, _ = web(b)
    assert "belongs to the user" in run(w, "tab t2")
    assert run(w, "tab t1") == "ok"


def test_a_stopped_task_does_nothing():
    b = FakeBrowser()
    with pytest.raises(ValueError, match="stopped"):
        run(web(b, stopped=lambda: True)[0], "look")
    assert b.ran == []


# --------------------------------------------------------------- the download
def test_a_changed_download_is_not_installed(tmp_path, monkeypatch):
    part = install.KIT
    if sys.platform == "linux":  # there the kit comes with Colleo's package, and only the browser is downloaded
        part, kit = install.ENGINE, tmp_path / "colleo-browse"
        kit.write_text("#!/bin/sh\n")
        kit.chmod(0o755)
        monkeypatch.setenv("COLLEO_BROWSE_PROGRAM", str(kit))
    if not install.supported():
        pytest.skip("no browser for this computer yet")
    bad = tmp_path / "kit.tar.gz"
    bad.write_bytes(b"something else")
    monkeypatch.setenv(f"COLLEO_BROWSER_{part.upper()}", str(bad))
    with pytest.raises(install.InstallError, match=f"is not the {part} this Colleo expects"):
        install.install(root=tmp_path / "b", kit_only=part == install.KIT)
    assert not install.ready(kit_only=part == install.KIT, root=tmp_path / "b")
    assert browser.chosen(tmp_path / "b") == browser.OFF


def test_every_pin_is_a_fixed_https_file():
    for part in install.pins().values():
        for p in part["files"].values():
            assert p["url"].startswith("https://") and len(p["sha256"]) == 64 and p["size"] > 1_000_000


def test_a_colleague_cannot_reach_the_browser_past_the_check(tmp_path):
    from colleo.team import lock

    home = tmp_path / "home"
    browser.save_settings(home / ".colleo" / "browser", port=4999)
    assert '(deny network-outbound (remote tcp "localhost:4999"))' in lock.profile(
        tmp_path / "c", tmp_path / "t", home=home
    )


# --------------------------------------------------------------- the transfer
def cookies(file, key):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    def seal(host, text):
        plain = hashlib.sha256(host.encode()).digest() + text.encode()
        plain += bytes([16 - len(plain) % 16]) * (16 - len(plain) % 16)
        e = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).encryptor()
        return b"v10" + e.update(plain) + e.finalize()

    db = sqlite3.connect(file)
    db.execute("create table meta (key, value)")
    db.execute("insert into meta values ('version', '24')")
    db.execute(
        "create table cookies (host_key, name, value, encrypted_value, path, expires_utc, is_secure, is_httponly, samesite, "
        "has_expires, top_frame_site_key, last_access_utc)"
    )
    for host, name, text, used in [
        (".google.com", "SID", "g-1", 5), ("mail.google.com", "M", "g-2", 9), ("www.bank.co.uk", "B", "b-1", 7),
    ]:  # fmt: skip
        row = (host, name, "", seal(host, text), "/", 13_500_000_000_000_000, 1, 1, 1, 1, "", used)
        db.execute(f"insert into cookies values ({','.join('?' * 12)})", row)
    db.commit()
    db.close()


@pytest.fixture
def chrome(tmp_path, monkeypatch):
    """As Chrome lies on a Mac, whatever this computer is (Windows' own: test_browser_windows.py)."""
    monkeypatch.setattr(signins, "LINUX", False)
    monkeypatch.setattr(signins, "WINDOWS", False)
    folder = tmp_path / "Google" / "Chrome" / "Default"
    folder.mkdir(parents=True)
    cookies(folder / "Cookies", b"k" * 16)
    monkeypatch.setattr(signins, "support", lambda: tmp_path)
    monkeypatch.setattr(signins, "_key", lambda _: pytest.fail("the key is not needed yet"))
    return "chrome/Default"


def test_the_list_shows_names_only_and_needs_no_key(chrome):
    assert signins.sources() == [{"id": chrome, "name": "Google Chrome"}]
    assert signins.sites(chrome) == [{"site": "google.com"}, {"site": "bank.co.uk"}]


def test_only_the_picked_websites_are_read(chrome):
    got = signins.read(chrome, ["google.com"], key=b"k" * 16)
    assert {c["value"] for c in got} == {"g-1", "g-2"}
    assert [c.get("domain") or c["url"] for c in got] == [".google.com", "https://mail.google.com/"]
    assert "b-1" not in json.dumps(got)


def test_a_wrong_key_copies_nothing(chrome):
    assert signins.read(chrome, ["google.com"], key=b"x" * 16) == []


@pytest.mark.skipif(sys.platform == "win32", reason="the chore tools need macOS or Linux")
def test_the_tool_is_offered_only_with_the_browser(monkeypatch):
    from colleo.mcp import chores, colleague

    for m in (chores, colleague):
        for on in ("0", "1"):
            monkeypatch.setenv("COLLEO_BROWSE", on)
            names = {t.name for t in asyncio.run(m.build().list_tools())}
            assert ("browse" in names) is (on == "1")


@pytest.mark.skipif(sys.platform == "win32", reason="the plugin is offered on a Mac or Linux")
def test_auto_mode_still_asks_before_a_lasting_step_on_a_website():
    from types import SimpleNamespace as NS

    from colleo.server.session import Session

    asked = []

    async def ask(cmd, verdict):
        asked.append(cmd.raw)
        return False

    s = NS(id="0" * 20, mode="background", ws=None)
    brain = NS(gate=NS(mode="on", confirmations=False, ask=ask), killswitch=NS(stopped=False))
    began = []

    async def goes_offscreen():
        began.append(1)

    s.goes_offscreen = goes_offscreen
    w = Session.web(s, brain)
    w.b = FakeBrowser(BUTTON | {"name": "Buy now"})
    assert "user said no" in run(w, "click @e5")
    assert asked == ["Click 'Buy now' on shop.example"] and w.b.ran == [] and began


def test_a_question_reads_like_a_sentence():
    from colleo.commands import Command
    from colleo.safety.gate import describe_command

    what = "Click 'Buy now' on shop.example"
    assert describe_command(Command("web", {"step": what}, what)) == what


def test_the_main_model_gets_the_answer_on_its_next_turn():
    from colleo.commands import parse_line

    cmd = parse_line('web fill @e3 "Anna"')
    assert (cmd.verb, cmd.args) == ("web", {"step": 'fill @e3 "Anna"'})


@pytest.mark.skipif(sys.platform == "win32", reason="the browser needs macOS or Linux")
def test_a_browser_that_is_busy_is_not_started_again(tmp_path, monkeypatch):
    from colleo.browser import engine

    e, answers, did = engine.Engine(tmp_path, "chromium"), [None, None, "ws://x"], []
    monkeypatch.setattr(e, "running", lambda: {"pid": 1, "how": "hidden", "core": "chromium"})
    monkeypatch.setattr(e, "address", lambda: answers.pop(0) if answers else None)
    monkeypatch.setattr(e, "_stop", lambda: did.append("stop"))
    monkeypatch.setattr(e, "_start", lambda *_: did.append("start"))
    e.ensure_now()
    assert did == []
    monkeypatch.setattr(engine, "BUSY_S", 0.3)
    e.ensure_now()  # it never answers
    assert did == ["stop", "start"]


def test_a_step_that_did_not_reach_the_browser_is_tried_again(tmp_path, monkeypatch):
    b, tried = tool.Browser(tmp_path), []

    async def step(_, *argv, **more):
        tried.append(argv)
        if len(tried) < 3:
            raise tool.BrowserError("✗ no DevTools server answers on 127.0.0.1:1 (timed out) (unreachable)")
        return "done"

    async def now(_):
        pass

    monkeypatch.setattr(b, "_command", step)
    monkeypatch.setattr(tool.asyncio, "sleep", now)
    assert asyncio.run(b.command("s", "click", "@e1")) == "done" and len(tried) == 3
