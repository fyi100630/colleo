"""The browser plugin's second engine: the bridge between the two, the savings,
and the WebKit program itself (where it was built)."""

import asyncio
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import pytest

from colleo import browser
from colleo.browser import bridge, engine, saver
from colleo.browser.tool import Browsers, Web

ROOT = Path(__file__).resolve().parents[1]
PROGRAM = next(
    (
        p
        for p in (
            ROOT / "app/.build/out/Products/Debug/colleo-webkit",
            ROOT / "app/.build/debug/colleo-webkit",
            ROOT / "clients/linux/app/colleo-webkit",
        )
        if p.is_file() and (sys.platform == "linux") == ("clients" in p.parts)
    ),
    None,
)


PYTHON = os.environ.get("COLLEO_PYTHON", "/usr/bin/python3")  # the system's, which has WebKitGTK


def runs():
    """On Linux it needs WebKitGTK and a screen, one nobody sees included."""
    if sys.platform != "linux":
        return sys.platform == "darwin" and PROGRAM is not None
    ask = "import gi; [gi.require_version(*x) for x in (('Gtk', '3.0'), ('WebKit2', '4.1'))]"
    has = os.path.exists(PYTHON) and not subprocess.run([PYTHON, "-c", ask], capture_output=True).returncode
    return has and bool(os.environ.get("DISPLAY") or shutil.which("Xvfb"))


webkit = pytest.mark.skipif(not runs(), reason="the WebKit program was not built, or cannot run here")


def system(**k):
    return saver.System(
        **({"memory": 8 << 30, "pressure": 1, "on_battery": False, "percent": 100, "low_power": False} | k)
    )


def test_only_helpers_that_wait_for_long_lose_their_pages():
    used = {f"h{i}": 1000.0 + i for i in range(8)}
    tabs = dict.fromkeys(used, 1)
    assert saver.to_sleep(used, tabs, 1000 + 60, system()) == []
    assert saver.to_sleep(used, tabs, 1000 + 1300, system()) == ["h0", "h1"]  # the oldest, down to what may stay awake
    assert saver.to_sleep(used, tabs, 1000 + 400, system()) == []
    assert saver.to_sleep(used, tabs, 1000 + 400, system(pressure=2)) == ["h0", "h1"]


def test_both_engines_give_the_safety_check_the_same_facts():
    patch = "\n".join(
        x[1:] for x in (ROOT / "browser/colleo.patch").read_text(encoding="utf-8").splitlines() if x.startswith("+")
    )
    swift = (ROOT / "app/Sources/colleo-webkit/PageScript.swift").read_text(encoding="utf-8")
    keys = r"\b(tag|type|role|name|title|label|placeholder|id|class|autocomplete|href|editable|inframe|dialog|form|method|fields|search|password|send|submits)\b(?=:|,)"
    ours = patch[patch.index("const FACTS_OF") : patch.index("}`;")]
    theirs = swift[swift.index("tag, type, role") :][:2500]
    assert set(re.findall(keys, ours[ours.index("return {\n") :])) <= set(re.findall(keys, theirs))


def test_the_bridge_reads_where_chromium_keeps_something(tmp_path):
    import sqlite3

    folder = tmp_path / "ardia" / "Chromium" / "Default"
    (folder / "IndexedDB" / "https_www.shop.example_0").mkdir(parents=True)
    (folder / "IndexedDB" / "http_127.0.0.1_8080").mkdir()
    db = sqlite3.connect(folder / "LocalStorage")
    db.execute("create table maps(row_id integer primary key, storage_key blob, last_accessed integer)")
    for n, key in enumerate(
        (b"https://a.example/", b"https://frame.example/^0https://a.example", b"chrome://settings/")
    ):
        db.execute("insert into maps(storage_key, last_accessed) values(?, ?)", (key, n))
    db.commit()
    db.close()
    assert bridge._places(tmp_path) == ["https://a.example", "http://127.0.0.1:8080", "https://www.shop.example"]


def test_nothing_changes_when_the_sign_ins_cannot_be_read(tmp_path, monkeypatch):
    async def fails(_):
        raise engine.EngineBusy("no")

    monkeypatch.setattr(bridge, "_dump", fails)
    monkeypatch.setattr(browser.windows, "ONE", False)  # where there are two engines to change between
    monkeypatch.setattr(engine.Engine, "used", lambda self: True)
    with pytest.raises(engine.EngineBusy):
        asyncio.run(bridge.change(browser.WEBKIT, tmp_path))
    assert browser.core(tmp_path) == browser.CHROMIUM


class Pages(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        if self.path == "/in":
            self.send_header("Set-Cookie", "stay=1; Max-Age=9999; HttpOnly")
            self.send_header("Set-Cookie", "visit=2; HttpOnly")
        self.end_headers()
        body = {
            "/in": "<script>localStorage.setItem('k','v')</script>stored",
            "/form": "<label>Name <input name=n></label><form method=post><input name=q placeholder=Q><button>Delete account</button></form>",
        }.get(self.path) or "cookies:[" + (
            self.headers.get("Cookie") or ""
        ) + "] <script>document.write('local:'+localStorage.getItem('k'))</script>"
        self.wfile.write(f"<title>t</title><body>{body}</body>".encode())


@pytest.fixture
def home(monkeypatch):
    root = Path(tempfile.mkdtemp(prefix="cwk", dir="/tmp"))  # short: it holds a socket
    monkeypatch.setenv("COLLEO_BROWSER_HOME", str(root))
    monkeypatch.setenv("COLLEO_WEBKIT", str(PROGRAM))
    browser.save_settings(core=browser.WEBKIT, use=browser.OWN)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    engine.Engine().stop_now()
    engine.Engine().forget_webkit()
    server.shutdown()
    shutil.rmtree(root, ignore_errors=True)


@webkit
def test_webkit_does_the_steps_asks_and_keeps_sign_ins(home):
    asked = []

    async def ask(what):
        asked.append(what)
        return False

    async def go():
        both = Browsers()
        w, b = Web(both, "s", ask), both.sides[browser.WEBKIT]
        out = (await w.run([f"open {home}/form", 'fill @e1 "Anna"', "look"]))["text"]
        assert 'textbox "Name"' in out and "Anna" in out
        # What is typed stays when the pages rest.
        await b.command("s", "sleep", wake=False)
        assert "Anna" in (await w.run(["look"]))["text"]
        await w.run([f"open {home}/in"])
        await b.engine.stop()
        out = (await w.run([f"open {home}/show", "read"]))["text"]
        assert "stay=1" in out and "visit=2" in out and "local:v" in out
        # Out to the bridge's own form, and back into an empty browser.
        kept = await bridge._dump(b.engine)
        assert {c["name"] for c in kept["cookies"]} == {"stay", "visit"} and home in kept["storage"]
        assert os.stat(b.root / "origins.json").st_mode & 0o77 == 0
        await b.engine.stop()
        b.engine.forget_webkit()
        browser.save_settings(store=str(uuid.uuid4()).upper())
        (b.root / "webkit-session.json").unlink(missing_ok=True)
        assert "stay=1" not in (await w.run([f"open {home}/show", "read"]))["text"]
        await bridge._load(engine.Engine(), json.loads(json.dumps(kept)))
        out = (await w.run([f"open {home}/show", "read"]))["text"]
        assert "stay=1" in out and "visit=2" in out and "local:v" in out
        assert "not a web address" in (await w.run(["open file:///etc/passwd"]))["text"]

    asyncio.run(go())


@webkit
def test_no_hidden_browser_stays_when_colleo_quits(home):
    import signal
    import socket
    import subprocess
    import time

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        number = s.getsockname()[1]
    asyncio.run(engine.Engine().ensure())  # as after a crash
    p = subprocess.Popen(
        [sys.executable, "-m", "colleo.cli", "serve", "--port", str(number), "--provider", "fake"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )  # fmt: skip

    def gone():
        for _ in range(100):
            if engine.Engine().running() is None:
                return True
            time.sleep(0.1)

    try:
        assert gone()
        asyncio.run(engine.Engine().ensure())
        p.send_signal(signal.SIGTERM)
        assert p.wait(5) and engine.Engine().running() is None
    finally:
        p.kill()
        p.stdout.close()


class Embeds(Pages):
    def do_GET(self):
        port = self.server.server_address[1]
        pages = {
            "/": f"<title>t</title><p>outside</p><iframe src='http://localhost:{port}/in' width=400 height=200></iframe>",
            "/in": "<p>inside</p><form action=/sent><input aria-label=Word name=q><button>Go</button></form>",
        }
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(pages.get(self.path, "<p>it arrived</p>").encode())


@webkit
@pytest.mark.skipif(sys.platform != "linux", reason="only there embedded pages ask for their work themselves")
def test_a_page_of_another_website_inside_a_page_works_too(home):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Embeds)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    async def go():
        async def ask(_):
            return True

        w = Web(Browsers(), "s", ask)
        out = (await w.run([f"open http://127.0.0.1:{server.server_address[1]}/", "look"]))["text"]
        assert 'textbox "Word" [ref=f1e1]' in out
        out = (await w.run(['fill @f1e1 "Anna"', "press Enter", "read"]))["text"]
        assert "outside" in out and "it arrived" in out

    try:
        asyncio.run(go())
    finally:
        engine.Engine().stop_now()
        server.shutdown()


@webkit
@pytest.mark.skipif(sys.platform != "linux", reason="only there it needs a screen")
def test_without_a_screen_it_brings_one_and_takes_it_away(home, monkeypatch):
    for k in ("DISPLAY", "WAYLAND_DISPLAY"):
        monkeypatch.delenv(k, raising=False)
    if shutil.which("Xvfb") is None:
        pytest.skip("needs the package xvfb")
    e = engine.Engine()
    e.ensure_now()
    screen = e._state()["screen"]
    assert Path(f"/proc/{screen}").exists()
    e.stop_now()
    assert not Path(f"/proc/{screen}").exists()
