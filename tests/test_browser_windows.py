"""Colleo Browser on Windows: Colleo's own Chromium as a second program. It runs
here on any system that has the pinned Electron: ELECTRON=/path/to/electron."""

import asyncio
import base64
import hashlib
import http.server
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

import pytest

from colleo import browser, channel
from colleo.browser import bridge, engine, install, signins, windows
from colleo.browser.tool import Browsers, Web

ROOT = Path(__file__).resolve().parents[1]
ELECTRON = os.environ.get("ELECTRON", "")
runs = pytest.mark.skipif(not ELECTRON or sys.platform == "win32", reason="needs ELECTRON=/path/to/electron")


@pytest.fixture
def by_port(monkeypatch):
    monkeypatch.setenv("COLLEO_CHANNEL", "port")


def test_only_who_can_read_the_file_is_answered(by_port, tmp_path):
    async def go():
        async def echo(reader, writer):
            writer.write(b"you said " + await reader.readline())
            await writer.drain()
            writer.close()

        path = tmp_path / "t"
        server = await channel.serve(echo, path)
        # On Windows the bits say nothing: the file has the access list of the user's own folder.
        assert channel.answers(path) and (sys.platform == "win32" or path.stat().st_mode & 0o77 == 0)
        reader, writer = await channel.connect(path)
        writer.write(b"hello\n")
        assert await reader.readline() == b"you said hello\n"
        reader, writer = await asyncio.open_connection("127.0.0.1", channel.read(path)[0])
        writer.write(b"0" * 64 + b"\nhello\n")
        assert await reader.read() == b""
        server.close()
        path.write_text("{}")
        with pytest.raises(ConnectionRefusedError):
            await channel.connect(path)
        assert not channel.answers(path)

    asyncio.run(go())


def test_it_is_used_only_after_the_user_asked_for_it(tmp_path, monkeypatch):
    monkeypatch.setattr(windows, "ONE", True)
    monkeypatch.setenv("COLLEO_WEBKIT", sys.executable)
    assert install.supported() and browser.chosen(tmp_path) == browser.OFF and install.to_download() == 0
    install.install(root=tmp_path)
    assert browser.chosen(tmp_path) == browser.OWN and browser.core(tmp_path) == browser.WEBKIT
    assert not browser.picks(tmp_path)


def test_the_settings_page_learns_that_there_is_one_browser(tmp_path, monkeypatch, capsys):
    from colleo import cli

    monkeypatch.setattr(windows, "ONE", True)
    monkeypatch.setenv("COLLEO_WEBKIT", sys.executable)
    monkeypatch.setenv("COLLEO_BROWSER_HOME", str(tmp_path))
    assert cli.main(["browser", "status"]) == 0
    before = json.loads(capsys.readouterr().out)
    assert before["one"] and before["supported"] and not before["ready"] and before["use"] == "off"
    assert cli.main(["browser", "install"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "ready"
    assert cli.main(["browser", "status"]) == 0
    after = json.loads(capsys.readouterr().out)
    assert after["ready"] and after["use"] == "own" and after["core"] == "chromium" and not after["webkit"]
    assert cli.main(["browser", "use", "off"]) == 0 and cli.main(["browser", "remove"]) == 0


def test_the_browsers_of_windows_are_found_where_they_lie(tmp_path, monkeypatch):
    monkeypatch.setattr(signins, "LINUX", False)
    monkeypatch.setattr(signins, "WINDOWS", True)
    for name in ("LOCALAPPDATA", "APPDATA"):
        monkeypatch.setenv(name, str(tmp_path / name))
    for name in ("Vivaldi/User Data/Default", "Google/Chrome/User Data/Default"):
        (tmp_path / "LOCALAPPDATA" / name / "Network").mkdir(parents=True)
        (tmp_path / "LOCALAPPDATA" / name / "Network/Cookies").touch()
    assert signins.sources() == [{"id": "vivaldi/Default", "name": "Vivaldi"}]  # Chrome seals its own for itself


def test_a_cookie_of_a_chromium_on_windows_opens_only_with_its_key():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key, nonce = AESGCM.generate_key(256), os.urandom(12)
    seal = lambda text: b"v10" + nonce + AESGCM(key).encrypt(nonce, text, None)  # noqa: E731
    bound = hashlib.sha256(b".a.example").digest() + b"value"
    assert signins._open_windows(seal(b"value"), key, ".a.example", 23) == "value"
    assert signins._open_windows(seal(bound), key, ".a.example", 24) == "value"
    assert signins._open_windows(seal(bound), key, ".b.example", 24) is None
    assert signins._open_windows(seal(b"value"), bytes(32), ".a.example", 23) is None
    assert signins._open_windows(b"v20" + seal(b"value")[3:], key, ".a.example", 23) is None


class Pages(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        port = self.server.server_address[1]
        self.send_response(200)
        if self.path == "/file":
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", "attachment; filename=a.bin")
        else:
            self.send_header("Content-Type", "text/html")
        if self.path == "/in":
            self.send_header("Set-Cookie", "stay=1; Max-Age=9999; HttpOnly")
            self.send_header("Set-Cookie", "visit=2; HttpOnly")
        self.end_headers()
        body = {
            "/in": "<script>localStorage.setItem('k','v')</script>stored",
            "/form": "<label>Name <input name=n></label><a href=/show target=_blank>New</a>"
            "<button onclick=\"document.title=confirm('Sure?')\">Ask</button><button onclick=\"location='mailto:a@b'\">Mail</button>",
            "/outer": f"<p>outside</p><iframe src='http://localhost:{port}/inner' width=400 height=200></iframe>",
            "/inner": "<p>inside</p><form action=/sent><input aria-label=Word name=q><button>Go</button></form>",
            "/sent": "it arrived",
            "/paint": "<body style='background:#f00;margin:0'><input style='position:absolute;left:0;top:0;width:100vw;height:50vh'>",
        }.get(self.path.partition("?")[0]) or (
            f"cookies:[{self.headers.get('Cookie') or ''}] <script>document.write('local:'+localStorage.getItem('k'))</script>"
        )
        self.wfile.write(f"<title>t</title><body>{body}</body>".encode())


@pytest.fixture
def home(monkeypatch, by_port):
    root = Path(tempfile.mkdtemp(prefix="cwb"))
    program = root / "program"
    shell = ROOT / "clients/windows/app/shell"
    program.write_text(f'#!/bin/sh\nexec "{ELECTRON}" --no-sandbox "{shell}" "$@"\n')
    program.chmod(0o755)
    monkeypatch.setattr(windows, "ONE", True)
    monkeypatch.setenv("COLLEO_BROWSER_ONE", "1")
    monkeypatch.setenv("COLLEO_BROWSER_HOME", str(root))
    monkeypatch.setenv("COLLEO_WEBKIT", str(program))
    install.install()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    engine.Engine().stop_now()
    server.shutdown()
    shutil.rmtree(root, ignore_errors=True)


def helper(asked=None):
    async def ask(what):
        if asked is not None:
            asked.append(what)
        return True

    both = Browsers()
    return both, Web(both, "s", ask), both.sides[browser.WEBKIT]


@runs
def test_it_does_the_steps_and_keeps_sign_ins(home):
    async def go():
        _, w, b = helper()
        out = (await w.run([f"open {home}/form", 'fill @e1 "Anna"', "look"]))["text"]
        assert 'textbox "Name"' in out and "Anna" in out
        await b.command("s", "sleep", wake=False)
        assert "Anna" in (await w.run(["look"]))["text"]
        await w.run([f"open {home}/in"])
        await b.command("s", "sleep", wake=False)  # nothing was typed: only its address is kept
        assert "stored" in (await w.run(["read"]))["text"]
        await b.engine.stop()
        out = (await w.run([f"open {home}/show", "read"]))["text"]
        assert "stay=1" in out and "visit=2" in out and "local:v" in out
        kept = await bridge._dump(b.engine)
        assert {c["name"] for c in kept["cookies"]} == {"stay", "visit"} and home in kept["storage"]
        await b.engine.stop()
        b.engine.forget_webkit()
        browser.save_settings(store=str(uuid.uuid4()).upper())
        assert "stay=1" not in (await w.run([f"open {home}/show", "read"]))["text"]
        await bridge._load(engine.Engine(), json.loads(json.dumps(kept)))
        out = (await w.run([f"open {home}/show", "read"]))["text"]
        assert "stay=1" in out and "visit=2" in out and "local:v" in out

    asyncio.run(go())


@runs
def test_what_a_page_wants_of_the_computer_is_told_and_not_done(home):
    async def go():
        _, w, _ = helper()
        out = (await w.run([f"open {home}/form", "click @e3"]))["text"]
        assert "The page asked: Sure? It was answered with Cancel" in out
        out = (await w.run(["click @e4"]))["text"]
        assert "tried to open another app (mailto)" in out
        assert "it is a file to download" in (await w.run([f"open {home}/file"]))["text"]
        out = (await w.run([f"open {home}/form", "click @e2"]))["text"]
        assert "It opened in a new tab" in out and "/show" in out
        assert "did not open" in (await w.run(["open http://127.0.0.1:9/"]))["text"]

    asyncio.run(go())


@runs
def test_an_embedded_page_of_another_website_works_too(home):
    async def go():
        _, w, _ = helper()
        out = (await w.run([f"open {home}/outer", "look"]))["text"]
        assert 'textbox "Word" [ref=f1e1]' in out
        out = (await w.run(['fill @f1e1 "Anna"', "press Enter", "read"]))["text"]
        assert "outside" in out and "it arrived" in out

    asyncio.run(go())


@runs
def test_the_stage_shows_the_page_live_and_takes_the_users_hand(home):
    async def go():
        both, w, b = helper()
        await w.run([f"open {home}/paint"])
        seen = []

        async def send(p):
            seen.append(p)

        stage = both.stage("s")
        stage.send = send
        await both.hand("s", {"kind": "show"})
        for _ in range(100):
            await asyncio.sleep(0.05)
            if seen:
                break
        assert base64.b64decode(seen[0]["jpeg"])[:2] == b"\xff\xd8" and stage.size == (1280, 900)
        for kind in ("down", "up"):
            await both.hand("s", {"kind": kind, "x": 0.5, "y": 0.2, "clicks": 1})
        await both.hand("s", {"kind": "text", "text": "by hand"})
        for _ in range(60):
            await asyncio.sleep(0.05)
            if "by hand" in await b.command("s", "snapshot"):
                break
        else:
            raise AssertionError("what the user typed did not arrive")
        before = len(seen)
        await both.hand("s", {"kind": "hide"})
        assert before > 1

    asyncio.run(go())


@runs
def test_nobody_steers_it_while_the_user_signs_in(home):
    e = engine.Engine()
    e.open_now(engine.SIGN_IN, [f"{home}/in"])
    end = time.monotonic() + 15
    while not e.address() and time.monotonic() < end:
        time.sleep(0.1)
    with pytest.raises(engine.EngineBusy):
        asyncio.run(e.ask(session="s", argv=["read"]))
    with pytest.raises(engine.EngineBusy):
        e.ensure_now()
    e.stop_now()
    assert e.running() is None
