"""The Windows app (clients/windows/app) on any system: its loop, its windows and
displays, what it says to the shell, its own QR codes and updates. A recorder
stands in for Electron; nothing is captured, clicked or sent."""

import contextlib
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "clients/windows/app"
SHARED = ROOT / "clients/linux/app"
PACKAGING = ROOT / "clients/windows/packaging"


def load():
    """The app's modules, without leaving its short names (or the Ubuntu app's) behind."""
    names = {p.stem for d in (APP, SHARED) for p in d.glob("*.py")}
    kept = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    path = list(sys.path)
    sys.path.insert(0, str(APP))
    try:
        importlib.import_module("colleo_app")
        return SimpleNamespace(**{n: sys.modules[n] for n in names if n in sys.modules})
    finally:
        sys.path[:] = path
        for n in names:
            sys.modules.pop(n, None)
        sys.modules.update(kept)


app = load()
Rect = app.toolkit.Rect


def display(x, y, w, h, scale=1.0, px=None, primary=False, name="Screen", bar=48):
    box = lambda x, y, w, h: {"x": x, "y": y, "width": w, "height": h}  # noqa: E731
    px = px or (x, y, round(w * scale), round(h * scale))
    return {
        "name": name, "primary": primary, "scale": scale, "bounds": box(x, y, w, h), "work": box(x, y, w, h - bar),
        "px": box(*px),
    }  # fmt: skip


class Shell(app.toolkit.Shell):
    def __init__(self, loop):
        super().__init__(loop, io.BytesIO(), io.BytesIO())
        self.said = []

    def do(self, what, **more):
        json.dumps(more)  # it has to fit in a line
        self.said.append((what, more))

    def of(self, what):
        return [m for w, m in self.said if w == what]


@pytest.fixture
def ui(tmp_path, monkeypatch):
    for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path / name))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    c = app.colleo_app
    monkeypatch.setattr(c.Ui, "start_client", lambda self: None)
    monkeypatch.setattr(app.computer, "apps", lambda: [])
    monkeypatch.setattr(app.computer.SpeechModels, "refresh", lambda self: None)
    monkeypatch.setattr(c, "Keys", lambda: SimpleNamespace(keys={}, problem="", save=lambda *_: ""))
    monkeypatch.setattr(app.desktop, "light_taskbar", lambda: False)
    monkeypatch.setattr(app.win32, "front", lambda: 0)
    pointer = [100, 100]
    monkeypatch.setattr(app.win32, "pointer", lambda: tuple(pointer))
    loop = app.toolkit.Loop()
    u = c.Ui(Shell(loop), loop)
    u.pointer_at = pointer
    u.on_hello([display(0, 0, 1600, 1000, primary=True)], False, False, {}, ["en-US"])
    yield u
    u.started = False
    loop.quit()


def run(ui, seconds=0.2):
    """The loop for a moment."""
    ui.loop.over = False
    ui.timer(seconds, ui.loop.quit)
    ui.loop.run()


# ---- the loop


def test_the_loop_keeps_time_and_order_and_survives_a_bad_moment(capsys):
    loop, out = app.toolkit.Loop(), []
    loop.when_idle(lambda: out.append("idle"))
    loop.soon(out.append, "first")
    loop.soon(lambda: 1 / 0)
    loop.soon(out.append, "second")
    ticks = []
    loop.every(10, lambda: ticks.append(1) or len(ticks) < 3)
    gone = loop.every(1, lambda: out.append("never"))
    loop.drop(gone)
    app.toolkit.Timer(loop, 0.15, loop.quit)
    threading.Thread(target=lambda: loop.soon(out.append, "thread")).start()
    loop.run()
    assert out.index("first") < out.index("second") and "never" not in out and "thread" in out
    assert "idle" in out and len(ticks) == 3, "it ends when it says no"
    assert "ZeroDivisionError" in capsys.readouterr().err


def test_a_question_waits_while_everything_else_goes_on():
    loop = app.toolkit.Loop()
    shell, went = Shell(loop), []
    loop.every(5, lambda: went.append(1) or True)
    app.toolkit.Timer(loop, 0.08, lambda: shell.answered(1, 2))
    assert shell.wait("ask", title="?") == 2 and len(went) > 3
    assert shell.of("ask") == [{"n": 1, "title": "?"}]


def test_events_of_the_shell_arrive_on_the_loop_and_its_end_ends_the_app():
    loop, heard, over = app.toolkit.Loop(), [], []
    lines = io.BytesIO(b'{"e":"tray","n":1}\nnot json\n{"e":"quit"}\n')
    shell = app.toolkit.Shell(loop, io.BytesIO(), lines)
    shell.listen(heard.append, lambda: (over.append(1), loop.quit()))
    loop.run()
    assert [m["e"] for m in heard] == ["tray", "quit"] and over == [1]


# ---- displays of different scales


def test_places_go_between_the_windows_units_and_real_pixels(ui):
    # A laptop at 150 % and a monitor at 100 % to its right, as Windows and Electron count them.
    ui.on_displays(
        [display(0, 0, 1280, 720, 1.5, primary=True), display(1280, 0, 1920, 1080, 1, (1920, 0, 1920, 1080))]
    )
    assert ui.to_ui(960, 540) == (640, 360)
    assert ui.to_ui(1930, 20) == (1290, 20)
    assert ui.to_px([1290, 20, 100, 50]) == [1930, 20, 100, 50]
    assert ui.to_px([600, 300, 100, 50]) == [900, 450, 150, 75]
    assert ui.display_at(2000, 5) == [1920, 0, 1920, 1080]
    assert ui.everywhere() == Rect(0, 0, 3200, 1080)
    assert ui.to_ui(-50, 10)[0] < 0, "the nearest display counts for a place beside them"


# ---- windows


def test_the_start_makes_every_floating_window_and_the_setup(ui):
    made = ui.shell.of("make")
    floats = [m["url"] for m in made if m["kind"] == "float"]
    assert floats[0] == "colleo://ui/hud.html#" and "colleo://ui/draw.html#draw" in floats
    assert [m["url"] for m in made if m["kind"] == "frame"] == ["colleo://ui/windows.html#setup"]
    assert len({m["id"] for m in made}) == len(made)


def test_a_framed_window_has_room_for_its_shadow_and_clicks_only_on_its_card(ui):
    w, m = ui.windows["setup"], app.toolkit.MARGIN
    assert w.outer == Rect(w.card.x - m, w.card.y - m, w.card.width + 2 * m, w.card.height + 2 * m)
    assert ui.shell.of("rects")[-1]["rects"] == [[m, m, w.card.width, w.card.height]]
    ui.shell.said.clear()
    w.set_card(10, 20, 720, 700)
    assert ui.shell.of("place")[-1] == {"id": w.id, "x": 10 - m, "y": 20 - m, "w": 720 + 2 * m, "h": 700 + 2 * m}
    assert w.screen_rects() == [[10, 20, 720, 700]]
    w.folded = True
    assert w.screen_rects() == [], "a minimized window covers nothing"


def test_a_window_on_a_small_display_fits_it(ui):
    ui.on_displays([display(0, 0, 1024, 600, primary=True)])
    ui.open_window("dashboard")
    card = ui.windows["dashboard"].card
    assert card.width <= 1024 and card.y >= 0 and card.y + card.height <= 552


def test_zoom_fills_the_display_and_goes_back(ui):
    ui.open_window("dashboard")
    w = ui.windows["dashboard"]
    before = w.card
    w.frame("zoom")
    assert w.full and w.card == Rect(0, 0, 1600, 952) == w.outer, "no shadow, no gap"
    w.frame("zoom")
    assert w.card == before and not w.full
    ui.open_window("settings")
    s = ui.windows["settings"]
    s.frame("zoom")
    assert not s.full, "as on the Mac, only the team's windows change size"


def test_the_window_follows_the_pointer_until_the_button_is_up(ui, monkeypatch):
    w, down = ui.windows["setup"], [True]
    monkeypatch.setattr(ui, "button_down", lambda: down[0])
    start = w.card
    w.frame("move")
    ui.pointer_at[:] = [150, 80]
    run(ui, 0.06)
    assert (w.card.x, w.card.y) == (start.x + 50, start.y - 20) and w.card[2:] == start[2:]
    down[0] = False
    run(ui, 0.06)
    ui.pointer_at[:] = [500, 500]
    run(ui, 0.06)
    assert w.card.x == start.x + 50, "it was let go"
    assert [m["on"] for m in ui.shell.of("held")] == [True, False]


@pytest.mark.parametrize(
    ("sides", "move", "want"),
    [
        ("e", (30, 99), (100, 100, 530, 400)),
        ("nw", (10, 20), (110, 120, 490, 380)),
        ("nw", (900, 900), (300, 200, 300, 300)),
        ("s", (0, -900), (100, 100, 500, 300)),
    ],
)
def test_an_edge_moves_alone_and_never_under_the_smallest_size(sides, move, want):
    assert app.toolkit.sized(Rect(100, 100, 500, 400), sides, *move, (300, 300)) == want


def test_a_page_hears_nothing_before_it_is_there_and_then_everything_in_order(ui):
    page = ui.hud.page
    ui.shell.said.clear()
    page.call("show", 1)
    page.call("show", 2)
    assert not ui.shell.of("call")
    page.loaded()
    assert [m["args"] for m in ui.shell.of("call")] == [(1,), (2,)]


def test_the_note_lets_every_click_through_and_is_no_window_of_ours(ui):
    ui.client = SimpleNamespace(send=lambda op: ops.append(op), close=lambda: None)
    ops = []
    ui.note.rects = [[0, 0, 200, 200, 0]]
    ui.note.shown = ui.hud.shown = True
    ui.hud.rects = [[44, 10, 640, 57, 28]]
    ui.hud.outer = Rect(400, 0, 728, 383)
    ui.told = None
    ui.tell_windows()
    first = next(op for op in ops if op["op"] == "windows")
    assert [444, 10, 640, 57] in first["rects"] and [0, 0, 200, 200] not in first["rects"]
    ui.client = None


def test_colleo_is_not_in_the_pictures_it_sends_unless_the_user_wants_that(ui):
    ui.app.status = "connected"
    ui.push()
    assert ui.shell.of("protect")[-1] == {"on": True}
    ui.settings.set("seeColleo", True)
    ui.push()
    assert ui.shell.of("protect")[-1] == {"on": False}


def test_a_menu_says_what_was_picked_and_gives_the_keyboard_back(ui, monkeypatch):
    went = []
    monkeypatch.setattr(ui, "focus_back", lambda: went.append("back"))
    ui.hud.shown = True
    ui.menu(ui.hud, [("A", lambda: went.append("a")), None, ("More", [("B", lambda: went.append("b"))])])
    asked = ui.shell.of("menu")[-1]
    assert asked["rows"] == [{"label": "A", "n": 0}, None, {"label": "More", "items": [{"label": "B", "n": 1}]}]
    ui.on_answer(asked["n"], 1)
    assert went == ["back", "b"] and not ui.hud.takes_keys


# ---- pages and files


def test_the_package_check_finds_every_file_of_every_page(capsys):
    assert app.colleo_app.check() == 0 and "missing: none" in capsys.readouterr().out


def test_files_are_served_with_a_policy_and_only_from_the_apps_own_folders(ui):
    ui.on_fetch(1, "colleo://ui/hud.html#", "")
    page = ui.shell.of("fetched")[-1]
    assert page["status"] == 200 and "default-src 'none'" in page["headers"]["content-security-policy"]
    for url in ("colleo://ui/../store.py", "colleo://ui/own/../colleo_app.py", "colleo://ui/own/%2e%2e/win32.py",
                "colleo://app/file/C:/Windows/win.ini", "colleo://app/board//etc/passwd", "colleo://other/x"):  # fmt: skip
        ui.on_fetch(2, url, "")
        assert ui.shell.of("fetched")[-1]["status"] == 404, url


def test_a_video_is_sent_in_the_parts_it_asks_for(ui):
    ui.answer(3, b"0123456789", "video/mp4", "bytes=2-4")
    m = ui.shell.of("fetched")[-1]
    assert (m["status"], m["headers"]["content-range"], m["body"]) == (206, "bytes 2-4/10", "MjM0")
    ui.answer(3, b"0123456789", "video/mp4", "bytes=50-")
    assert ui.shell.of("fetched")[-1]["status"] == 200


# ---- the app in front


def test_the_app_in_front_is_the_users_and_never_colleo_or_the_taskbar(ui, monkeypatch):
    w32, now = app.win32, [11]
    pids, classes = {11: 5, 12: 6, 13: 99, 14: 7}, {14: "Shell_TrayWnd"}
    monkeypatch.setattr(w32, "front", lambda: now[0])
    monkeypatch.setattr(w32, "pid_of", lambda w: pids.get(w, 0))
    monkeypatch.setattr(w32, "class_of", lambda w: classes.get(w, "X"))
    monkeypatch.setattr(ui, "own_pid", lambda: 99)
    names = {5: "Notepad", 6: "Paint"}
    monkeypatch.setattr(
        app.computer, "apps", lambda: [{"pid": p, "name": n, "active": pids[now[0]] == p} for p, n in names.items()]
    )
    ui.watch_front()
    run(ui, 0.1)
    assert ui.front_app() == ("Notepad", 5)
    for other in (13, 14):  # Colleo's own window, the taskbar
        now[0] = other
        ui.watch_front()
        run(ui, 0.05)
        assert ui.front_app() == ("Notepad", 5)
    now[0] = 12
    ui.watch_front()
    run(ui, 0.1)
    assert ui.front_app() == ("Paint", 6)


# ---- sound


def test_only_the_open_microphone_is_heard(ui):
    got, failed = [], []
    first = app.parts.Microphone(ui.shell, "", False, got.append, lambda: failed.append(1))
    second = app.parts.Microphone(ui.shell, "usb", True, got.append, lambda: failed.append(2))
    ui.on_sound({"e": "pcm", "id": first.id, "pcm": "AAA="})
    ui.on_sound({"e": "pcm", "id": second.id, "pcm": "AQI="})
    ui.on_sound({"e": "mic_failed", "id": second.id})
    assert got == [b"\x01\x02"] and failed == [2]
    second.close()
    ui.on_sound({"e": "pcm", "id": second.id, "pcm": "AQI="})
    assert len(got) == 1 and ui.shell.of("sound")[-1]["fn"] == "micOff"


def test_colleagues_speak_one_after_the_other_and_stop_at_once(ui):
    heard = []
    v = app.parts.ColleagueVoices(ui.speech_out, lambda who, text: heard.append(who))
    ui.speech_out.voices = [("Zira", "en-US"), ("Hanhan", "zh-TW")]
    v.say("The page is ready", "a", "", 0, "en")
    v.say("這個按鈕是藍色的", "b", "", 1, "en")
    said = [m["args"] for m in ui.shell.of("sound") if m["fn"] == "speak"]
    assert len(said) == 1 and said[0][2] == "Zira" and v.busy
    ui.speech_out.over(said[0][0])
    said = [m["args"] for m in ui.shell.of("sound") if m["fn"] == "speak"]
    assert said[1][2] == "Hanhan" and heard == ["a", "b"]
    v.stop()
    assert heard[-1] is None and not v.busy
    ui.speech_out.over(said[1][0])
    assert len(heard) == 3, "its end is no news after a stop"


# ---- this system's own


def test_shortcuts_read_as_on_a_windows_keyboard():
    assert app.desktop.shown("ctrl+alt+space") == "Ctrl + Alt + Space"
    assert app.desktop.shown("super+shift+escape") == "Win + Shift + Esc"
    assert "super+l" in app.desktop.RESERVED and app.store.DEFAULTS["open"] not in app.desktop.RESERVED


def test_words_name_windows_and_never_ubuntu():
    for code in ("en", "zh-Hant"):
        w = app.words.Words(code, (ROOT / "src/colleo/lang", SHARED / "ui/lang", APP / "lang"))
        said = [w("Key checked and saved in your keyring."), w("Virtual machines are not available on Ubuntu.")]
        assert not re.search("Ubuntu|keyring|鑰匙圈", " ".join(said)), said
        assert w(app.colleo_app.Ui.no_team)
    assert "同事" in w(app.colleo_app.Ui.no_team) and w(app.colleo_app.Ui.no_team) != app.colleo_app.Ui.no_team


def test_a_tool_is_set_up_with_its_makers_own_installer():
    for cli in app.plans.TOOLS:
        text = app.parts.setup_script(cli)
        assert re.findall(r"https://[^\s'\"`]+", text) == [app.plans.INSTALLERS[cli]] * 2
        assert app.plans.LOGIN[cli] in text and "{" * 2 not in text


SIGN_IN = """
import sys, time
print("Open https://auth.openai.com/oauth/authorize?x=1 now", flush=True)
time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 0)
"""


def test_a_sign_in_shows_its_page_and_its_end(tmp_path, monkeypatch):
    tool = tmp_path / "codex"
    tool.write_text(f"#!{sys.executable}\n{SIGN_IN}")
    tool.chmod(0o755)
    if sys.platform == "win32":
        pytest.skip("the stand-in is a script")
    pages, done = [], []
    app.parts.SignIn("codex", pages.append, lambda *how: done.append(how), launch=(str(tool), {}))
    end = time.monotonic() + 10
    while not done and time.monotonic() < end:
        time.sleep(0.02)
    assert pages == ["https://auth.openai.com/oauth/authorize?x=1"] and done == [(0, False)]


def test_a_qr_code_has_its_fixed_parts_and_grows_with_the_text():
    rows = app.qr.rows("https://example.com/app#code=482913")
    assert len(rows) == len(rows[0]) and rows[1].startswith(" #######") and rows[7].startswith(" #######")
    assert {len(app.qr.matrix("x" * n)) for n in (17, 18, 271)} == {21, 25, 57}
    with pytest.raises(ValueError):
        app.qr.matrix("x" * 272)
    # The example of ISO/IEC 18004's annex I: ten correction words for "01234567" as numbers.
    data = [0x10, 0x20, 0x0C, 0x56, 0x61, 0x80, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11, 0xEC, 0x11]
    assert app.qr.correction(data, 10) == [0xA5, 0x24, 0xD4, 0xC1, 0xED, 0x36, 0xC7, 0x87, 0x2C, 0x55]


# ---- updates


def test_an_update_is_checked_again_and_installed_only_after_the_app_ended(tmp_path):
    left = []
    port = SimpleNamespace(then_install=None, leave=lambda: left.append(1))
    u = app.colleo_app.Updates(lambda: "x", port, "0.9.1", tmp_path)
    assert u.command("check")[-1] == "windows-x64"
    msi = tmp_path / "download.msi"
    msi.write_bytes(b"MSI")
    assert "changed" in u.root("install", str(msi), "0" * 64, "0.9.2") and port.then_install is None
    good = hashlib.sha256(b"MSI").hexdigest()
    assert u.root("install", str(msi), good, "0.9.2") == ""
    msi.unlink()  # as updates.install does
    path, sha256 = port.then_install
    assert Path(path).read_bytes() == b"MSI" and sha256 == good and u.back_to is None


def test_the_installer_script_checks_the_file_while_nobody_can_change_it():
    text = (APP / "install-update.ps1").read_text()
    held, checked, run_, freed = (
        text.index(x) for x in ("[IO.File]::Open(", "$is -eq $Sha256", "-Verb RunAs", "$file.Dispose()")
    )
    assert held < checked < run_ < freed and "'Read', 'Read'" in text


# ---- the shell and the package


def test_the_shell_keeps_the_pages_away_from_the_system():
    main = (APP / "shell/main.js").read_text(encoding="utf-8")
    assert "\nquiet();\n" in main
    main += (APP / "shell/quiet.js").read_text(encoding="utf-8")
    for needle in ("sandbox: true", "contextIsolation: true", "nodeIntegration: false", 'action: "deny"',
                   "disable-component-update", "setSpellCheckerEnabled(false)", "onBeforeRequest"):  # fmt: skip
        assert needle in main, needle
    preload = (APP / "shell/preload.js").read_text(encoding="utf-8")
    assert re.findall(r"ipcRenderer\.(\w+)", preload) == ["send"], "a page can only say something"


def test_everything_the_app_asks_of_the_shell_is_there_and_the_other_way_round():
    main = (APP / "shell/main.js").read_text(encoding="utf-8")
    does = main[main.index("const DOES = {") : main.index("ipcMain.on(")]
    known = set(re.findall(r"^  (?:async )?(\w+)(?=\(m?\) \{|,$|: \w+,$)", does, re.MULTILINE))
    source = "\n".join(p.read_text(encoding="utf-8") for p in APP.glob("*.py"))
    asked = set(re.findall(r'shell\.(?:do|ask|wait)\(\s*"(\w+)"', source))
    assert asked <= known, asked - known
    events = set(re.findall(r'\bsay\("(\w+)"', main))
    heard = {n[3:] for n in dir(app.colleo_app.Ui) if n.startswith("on_")}
    assert events <= heard, events - heard


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize(
    "name",
    [
        "main.js",
        "apart.js",
        "drawtest.js",
        "fade.js",
        "python.js",
        "quiet.js",
        "through.js",
        "browser.js",
        "preload.js",
        "sound.js",
        "worklet.js",
    ],
)
def test_the_shells_scripts_parse(name):
    out = subprocess.run(["node", "--check", APP / "shell" / name], capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


def test_the_package_turns_electrons_side_doors_off_and_pins_what_it_downloads(tmp_path):
    sys.path.insert(0, str(PACKAGING))
    try:
        stage = importlib.import_module("stage_app")
    finally:
        sys.path.remove(str(PACKAGING))
        sys.modules.pop("stage_app", None)
    exe = b"MZ.." + stage.SENTINEL + bytes([1, 8]) + b"10111101" + b".."
    assert stage.fuses(exe) == b"MZ.." + stage.SENTINEL + bytes([1, 8]) + b"00001101" + b".."
    for broken in (b"MZ", exe + stage.SENTINEL, exe.replace(b"10111101", b"1r1r1101")):
        with pytest.raises(SystemExit):
            stage.fuses(broken)
    file = tmp_path / "x"
    file.write_bytes(b"other")
    with pytest.raises(SystemExit):
        stage.fetch("https://example.invalid/x", "0" * 64, file)
    assert not file.exists()
    stage.app(tmp_path / "app", "1.2.3")
    shared = {p.name for p in (tmp_path / "app/app/shared").iterdir()}
    assert {"core.py", "shared.py", "ui", "lang"} <= shared and not {"desktop.py", "colleo_app.py"} & shared
    assert json.loads((tmp_path / "app/package.json").read_text())["version"] == "1.2.3"
    # In the package this Python has the brain beside it. Here it can be anywhere, and -I leaves out
    # where `pip install --user` puts it: the check is told.
    program = tmp_path / "app/app/colleo_app.py"
    start = (
        f"import runpy, sys; sys.path.append({str(ROOT / 'src')!r}); sys.argv = [{str(program)!r}, '--check']; "
        f"runpy.run_path({str(program)!r}, run_name='__main__')"
    )
    out = subprocess.run([sys.executable, "-I", "-B", "-c", start], capture_output=True, text=True)
    assert out.returncode == 0 and "missing: none" in out.stdout, out.stderr


def test_every_settings_page_is_made_without_what_only_unix_has(ui, monkeypatch):
    """`os.sysconf` is not on Windows: the settings could not have opened."""
    for name in ("sysconf", "getuid", "killpg", "uname"):
        monkeypatch.delattr(os, name, raising=False)
    monkeypatch.setattr(app.win32, "memory", lambda: 8 << 30)
    view = ui.app.settings_view()
    assert view["speechTip"] == "whisper:small"
    first = view["speech"][0]
    assert first["id"] == "windows" and first["builtin"] and not view["speech"][1]["builtin"]
    monkeypatch.setattr(app.win32, "memory", lambda: 32 << 30)
    assert ui.app.settings_view()["speechTip"] == "parakeet:v3"


def test_a_window_let_go_at_an_edge_takes_its_place(ui, monkeypatch):
    t = app.toolkit
    screen, work = t.Rect(0, 0, 1600, 1000), t.Rect(0, 0, 1600, 960)
    at = lambda x, y: t.snapped(screen, work, x, y)  # noqa: E731
    assert at(800, 0) == "full" and at(800, 500) is None and at(800, 999) is None
    assert at(0, 500) == (0, 0, 800, 960) and at(1599, 500) == (800, 0, 800, 960)
    assert at(0, 5) == (0, 0, 800, 480) and at(1599, 995) == (800, 480, 800, 480)

    ui.open_window("settings")
    w = ui.windows["settings"]
    w.smallest = (600, 400)
    down = [True]
    monkeypatch.setattr(ui, "button_down", lambda: down[0])
    size = w.card[2:]

    def drag(*to):
        down[0] = True
        ui.pointer_at[:] = [w.card.x + 100, w.card.y + 14]
        w.frame("move")
        ui.pointer_at[:] = to
        run(ui, 0.05)
        down[0] = False
        run(ui, 0.05)

    drag(0, 500)
    assert w.card == (0, 0, w.ui.display_of(0, 500).work.width // 2, w.ui.display_of(0, 500).work.height)
    drag(700, 400)
    assert w.card[2:] == size
    drag(700, 0)
    assert w.full


def test_no_window_is_larger_than_the_screen_with_its_shadow(ui):
    """At 1024 x 768 Windows cut the wizard to 728 of its 816 pixels, and Colleo went on as if it had them all."""
    t = app.toolkit
    ui.on_displays([display(0, 0, 1024, 768, primary=True)])
    for name in ("setup", "settings", "dashboard"):
        if name in ui.windows:
            ui.windows[name].closed()
        ui.open_window(name)
        w = ui.windows[name]
        room = ui.all_displays[0].work
        # Only one that cannot work any smaller may reach over the edge, and then with its shadow alone.
        for n, least in ((2, w.smallest and w.smallest[0]), (3, w.smallest and w.smallest[1])):
            assert w.outer[n] <= room[n] or w.card[n] <= min(least or 0, room[n])
        assert w.rects[0][2:4] == list(w.card[2:]) and w.outer[3] == w.card.height + 2 * t.MARGIN


def test_a_window_in_its_place_at_an_edge_has_no_shadow(ui):
    """Half a screen and a shadow on both sides is more than a screen: Windows would cut it."""
    ui.open_window("settings")
    w = ui.windows["settings"]
    w.smallest = (600, 400)
    own = w.card
    ui.pointer_at[:] = [0, 500]
    w.dropped()
    assert w.outer == w.card and w.rects[0][:2] == [0, 0]
    w.zoom()
    w.zoom()  # from the whole screen back to its own size
    assert w.card[2:] == own[2:] and w.outer.width == own.width + 2 * app.toolkit.MARGIN


def test_a_window_of_one_size_goes_to_no_place_at_an_edge(ui):
    """As on the Mac, where only the team's windows can be resized, and as Windows does with such windows. The
    settings follow the pointer to the edge and stay where they are let go."""
    ui.open_window("settings")
    w = ui.windows["settings"]
    assert not w.smallest
    own = w.card
    ui.pointer_at[:] = [0, 500]
    w.dropped()
    assert w.card == own and not w.loose
    ui.open_window("chat")
    chat = ui.windows["chat"]
    chat.dropped()
    assert chat.card == app.toolkit.Rect(0, 0, 800, 952) and chat.loose


def test_without_transparency_a_window_has_no_shadow_around_it(ui):
    ui.args = ["--no-transparency"]
    ui.open_window("chat")
    w = ui.windows["chat"]
    assert w.outer == w.card and w.rects[0][:2] == [0, 0] and w.sizes
    w.page.loaded()
    w.tell_frame()
    said = [(m["fn"], m["args"]) for m in ui.shell.of("call") if m["id"] == w.id]
    assert ("filled_", (True,)) in said and ("sizes_", (True,)) in said


def test_a_picture_for_a_report_shows_every_window(ui):
    """--show-in-captures: none is kept out of captures, whatever happens."""
    ui.on_args(["--show-in-captures"], first=True)
    ui.app.status = "connected"
    for name in ("settings", "chat"):
        ui.open_window(name)
        ui.push()
    assert not any(m["on"] for m in ui.shell.of("protect")) and not ui.protected


def test_a_saved_key_opens_only_with_the_file_no_colleague_can_read(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    w = app.win32
    kept = w.seal("OPENAI_API_KEY", "sk-secret")
    assert b"sk-secret" not in kept and w.unseal("OPENAI_API_KEY", kept) == "sk-secret"
    assert w.unseal("ANTHROPIC_API_KEY", kept) is None and w.unseal("OPENAI_API_KEY", kept[:-1]) is None
    assert w.seal("A", "b") != w.seal("A", "b")
    w.seal_file().unlink()
    assert w.unseal("OPENAI_API_KEY", kept) is None
    assert w.unseal("OPENAI_API_KEY", b"by hand") == "by hand"


def test_everything_windows_loads_does_without_unix():
    """Names that only macOS and Linux have, outside a branch that asks first."""
    import ast

    only = {
        "os": {"sysconf", "getpgid", "setsid", "fork", "uname", "sched_getaffinity"},
        "signal": {"SIGPIPE", "SIGHUP"},
    }
    asks = {"src/colleo/rooms/podman.py", "src/colleo/rooms/wsl_inside.py", "src/colleo/rooms/store.py"}
    skip = {"colleo_app.py", "desktop.py", "light_browser.py", "models.py"}  # Ubuntu's own; models.memory is replaced
    files = [p for p in SHARED.glob("*.py") if p.name not in skip] + [*(ROOT / "src/colleo").rglob("*.py")]
    found = []
    for p in files:
        name = p.relative_to(ROOT).as_posix()
        if name in asks:
            continue
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.attr in only.get(n.value.id, ()):
                found.append(f"{name}:{n.lineno} {n.value.id}.{n.attr}")
    assert not found


def test_background_is_the_macs_and_not_linuxs_own_screen(ui):
    """Linux has a screen of Colleo's own to work on; on Windows the bound app is all there is."""
    s = ui.settings
    assert s["backgroundOn"] == "app" and app.store.CHOICES["backgroundOn"] == ("app",)
    s.set("mode", "background")
    assert not ui.app.own_screen and ui.app.greeting()["own_screen"] is False
    view = ui.settings_state()
    assert view["ownScreen"] is False and view["shareKept"] is False


def test_the_setup_of_a_tool_says_when_it_is_through(tmp_path, monkeypatch):
    p = app.plans
    window = SimpleNamespace(poll=lambda: None)
    monkeypatch.setattr(app.desktop, "powershell", lambda *_, **__: window)
    assert p.set_up("antigravity", tmp_path) == ""
    script = (tmp_path / "set-up-agy.ps1").read_text(encoding="utf-8-sig")
    assert "agy login" in script and "DBUS" not in script and script.count(".ended") == 2
    assert not p.set_up_ended("antigravity", tmp_path)
    (tmp_path / "set-up-agy.ps1.ended").write_text("0")
    assert p.set_up_ended("antigravity", tmp_path)
    assert p.set_up("antigravity", tmp_path) == "" and not p.set_up_ended("antigravity", tmp_path)
    window.poll = lambda: 1  # the user closed it
    assert p.set_up_ended("antigravity", tmp_path)


NODE = pytest.mark.skipif(not shutil.which("node"), reason="needs node")


def node(script):
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=20)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_no_window_is_made_see_through_as_a_whole():
    """After SetLayeredWindowAttributes, which is what Electron's `setOpacity` and `opacity` are, Windows takes no
    picture of a see-through window from UpdateLayeredWindow, and without a graphics card Chromium has no other
    way: every window of Colleo was there, took clicks, and could not be seen."""
    for file in set((APP / "shell").glob("*.js")) - {APP / "shell/drawtest.js"}:  # which shows just that
        code = re.sub(r"^\s*//.*$", "", file.read_text(encoding="utf-8"), flags=re.M)
        assert not re.search(r"\.setOpacity\(|getOpacity", code), file.name
    main = (APP / "shell/main.js").read_text(encoding="utf-8")
    assert "opacity:" not in main.split("new BrowserWindow({")[1].split("webPreferences")[0]


def test_what_windows_says_of_a_window_is_read_right():
    spec = importlib.util.spec_from_file_location("drawtest", APP / "drawtest.py")
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    assert d.styles(0x80028) == ["TOPMOST", "TRANSPARENT", "LAYERED"]
    assert d.colour(0x0000FF00) == [0, 255, 0] and d.colour(0x000000FF) == [255, 0, 0] and d.colour(0xFFFFFFFF) is None


@NODE
def test_the_draw_test_tells_seen_from_stuck_and_missing():
    file = json.dumps(str(APP / "shell/drawtest.js"))
    said = node(f"""
      const m = require("node:module"), load = m._load; m._load = (n, ...a) => (n === "electron" ? {{}} : load(n, ...a));
      const {{ verdict }} = require({file}), a = {{ middle: [255, 0, 255] }}, b = {{ middle: [0, 255, 0] }}, c = {{ middle: [9, 90, 200] }};
      console.log(JSON.stringify([verdict(a, b), verdict(a, a), verdict(a, c), verdict(c, c), verdict({{}}, {{}})]));""")
    out = node(f"""
      const m = require("node:module"), load = m._load; m._load = (n, ...a) => (n === "electron" ? {{}} : load(n, ...a));
      const {{ verdict }} = require({file}), bg = [9, 90, 200], see = [255, 0, 255], x = "WDA_EXCLUDEFROMCAPTURE";
      console.log(JSON.stringify([[bg, x], [see, x], [bg, "none"]].map(([middle, affinity]) => verdict({{ middle }}, {{ middle, affinity }}, true))));""")
    assert out == ["KEPT OUT", "IN CAPTURES", "IN CAPTURES"]
    assert said == ["SEEN", "STUCK on its first picture", "STUCK on its first picture", "NOT SEEN", "not known here"]


@NODE
def test_a_window_is_kept_out_of_captures_while_it_is_not_layered():
    """Windows 10 and Server 2022 refuse it for a layered window, and Colleo's are: they were in every picture."""
    file = json.dumps(str(APP / "shell/apart.js"))
    said = node(f"""
      Object.defineProperty(process, "platform", {{ value: "win32" }});
      const {{ setApart, showApart }} = require({file});
      // What Chromium and Windows do: asked when something changes in view, or as it is shown.
      const made = (seen) => {{
        const w = {{ seen, wants: false, layered: true, apart: false, through: true, webContents: {{ invalidate() {{ w.layered = true; }} }} }};
        const ask = () => {{ if (!w.layered) w.apart = w.wants; }};
        w.isVisible = () => w.seen;
        w.setIgnoreMouseEvents = (on) => {{ w.layered = w.through = on; }};
        w.setContentProtection = (on) => {{ if (on !== w.wants) {{ w.wants = on; if (w.seen) ask(); }} }};
        w.show = () => {{ ask(); w.seen = true; }};
        return w;
      }};
      const out = [];
      for (const lets of [true, false]) {{
        const a = made(true); setApart(a, true, lets); out.push([a.apart, a.layered, a.through]);
        const b = made(false); out.push(setApart(b, true, lets)); showApart(b, true, lets, () => b.show()); out.push([b.apart, b.layered, b.through]);
        setApart(b, false, lets); out.push([b.apart, b.layered]);
      }}
      const old = made(false); old.setContentProtection(true); old.show(); out.push(old.apart);
      console.log(JSON.stringify(out));""")
    one = lambda lets: [[True, True, lets], False, [True, True, lets], [False, True]]  # noqa: E731
    assert said == [*one(True), *one(False), False]


@NODE
def test_a_floating_window_comes_and_goes_in_its_page():
    shell = json.dumps(str(APP / "shell/fade.js"))
    said = node(f"""
      const {{fade}} = require({shell});
      const ran = [], r = {{ style: {{}}, animate: (k, o) => {{ ran.push([...k.opacity, o.duration]); return {{ cancel() {{ ran.push("cut"); }} }}; }} }};
      globalThis.window = globalThis; globalThis.document = {{ documentElement: r }};
      globalThis.getComputedStyle = () => ({{ opacity: "0.4" }});
      const at = [];
      for (const [on, ms, fresh] of [[true, 180, true], [false, 220, false], [true, 0, true]]) {{ eval(fade(on, ms, fresh)); at.push(r.style.opacity); }}
      console.log(JSON.stringify([ran, at]));""")
    assert said == [[[0, 1, 180], "cut", ["0.4", 0, 220], "cut"], [1, 0, 1]]


@NODE
def test_a_click_that_comes_from_nowhere_lands_on_the_window():
    """A finger or a program puts the pointer there and clicks at once. The settings let it through to
    the window behind them, so no button could be pressed and nothing be dragged that way."""
    shell = json.dumps(str(APP / "shell/through.js"))
    frame = {
        "kind": "frame",
        "bounds": {"x": 100, "y": 50, "width": 896, "height": 696},
        "rects": [[48, 48, 800, 600, 16]],
    }
    bar = {"kind": "float", "bounds": {"x": 100, "y": 0, "width": 728, "height": 383}, "rects": [[44, 10, 640, 57, 28]]}
    ask = [
        (frame, 0, 0), (frame, 400, 300), (frame, 110, 60), ({**frame, "through": True}, 0, 0),
        (bar, 0, 500), (bar, 300, 30), (bar, 300, 200),
    ]  # fmt: skip
    asked = json.dumps([[v, {"x": x, "y": y}] for v, x, y in ask])
    said = node(
        f"const {{takes}} = require({shell}); console.log(JSON.stringify({asked}.map(([v, p]) => takes(v, p))))"
    )
    #        away   card  shadow through  away   bar   below it
    assert said == [True, True, False, False, False, True, False]
    # Drawn without a graphics card, Windows itself lets clicks through where nothing is.
    said = node(
        f"const {{takes}} = require({shell}); console.log(JSON.stringify({asked}.map(([v, p]) => takes(v, p, true))))"
    )
    assert said == [True, True, True, False, True, True, True]


@NODE
def test_a_recorded_shortcut_names_its_key_also_without_a_place_on_the_keyboard():
    """Ctrl+Alt+Space from another program was kept as "ctrl+alt+ ", which is no shortcut."""
    page = (SHARED / "ui/windows.js").read_text(encoding="utf-8")
    part = page[page.index("const KEYS = {") : page.index("function shortcuts()")]
    script = """
const own = {}, set_ = {}, S = { values: {}, reserved: {} }, PAGE = "settings"; let heard;
const T = (x) => x, h = () => null, again = () => {}, post = () => {}, set = (k, v) => { set_[k] = v; };
const document = { addEventListener: (_n, f) => { heard = f; } };
%s
const press = (key, code) => { own.record = "open"; delete set_.open;
  heard({ key, code, ctrlKey: true, altKey: true, preventDefault() {}, getModifierState: () => false }); return set_.open; };
console.log(JSON.stringify([press(" ", "Space"), press(" ", ""), press("Enter", ""), press("ArrowUp", ""), press("k", ""), press("K", "KeyK"), press("F5", "")]));
"""
    names = ["space", "space", "return", "up", "k", "k", "f5"]
    part = "const window = {};" + part
    assert node(script % part) == [f"ctrl+alt+{n}" for n in names]
    # Keys that are a shortcut already come from the app: the same again ends it, another's are refused.
    told = """
const sent = []; post = (a, m) => sent.push([a, m.on]);
S.values = { open: "ctrl+alt+space", talk: "ctrl+space" };
const from = (combo) => { own.record = "open"; own.wrong = null; delete set_.open; window.recorded(combo); return [own.record, set_.open ?? null, !!own.wrong]; };
console.log(JSON.stringify([from("ctrl+alt+space"), from("ctrl+space"), from("ctrl+alt+k"), sent]));"""
    script = (
        script[: script.index("const press")]
        .replace("post = () => {}", "post_ = 0")
        .replace("const T", "let post; const T")
    )
    assert node(script % part + told) == [
        [None, None, False], [None, None, True], [None, "ctrl+alt+k", False], [["recording", False]] * 3
    ]  # fmt: skip


def test_a_shortcut_pressed_while_new_keys_are_recorded_goes_there_and_opens_nothing(ui):
    did = []
    ui.client, ui.app.handle = SimpleNamespace(send=lambda _op: None), lambda e: did.append((e["id"], e["down"]))
    press = lambda id_, down=True: ui.from_client(ui.client, {"event": "shortcut", "id": id_, "down": down})  # noqa: E731
    ui.open_window("settings")
    w = ui.windows["settings"]
    w.page.loaded()
    told = lambda: [m["args"] for m in ui.shell.of("call") if m["id"] == w.id and m["fn"] == "recorded"]  # noqa: E731
    w.active = True
    ui.ui_recording(w, on=True)
    press("colleo-open")
    ui.ui_recording(w, on=False)  # the page has them; the keys come up only now
    press("colleo-open", False)
    assert [list(a) for a in told()] == [[ui.settings["open"]]] and not did
    press("colleo-open")
    press("colleo-open", False)
    assert did == [("colleo-open", True), ("colleo-open", False)]
    # The stop keys always stop, and in another window the shortcuts are what they are.
    ui.ui_recording(w, on=True)
    press("colleo-alt-stop")
    w.active = False
    press("colleo-talk")
    assert did[2:] == [("colleo-alt-stop", True), ("colleo-talk", True)] and len(told()) == 2
    w.closed()
    press("colleo-call")
    assert did[-1] == ("colleo-call", True)


def test_a_picture_can_show_colleo_when_it_was_started_for_one(ui):
    ui.app.status = "connected"
    ui.push()
    assert ui.protected
    ui.on_args(["--background", "--show-in-captures"])
    assert not ui.protected and not ui.settings["seeColleo"]


@pytest.mark.skipif(
    not os.environ.get("ELECTRON") or sys.platform == "win32", reason="needs ELECTRON=/path/to/electron"
)
def test_the_draw_test_goes_through_every_kind_of_window(tmp_path):
    out = tmp_path / "report.txt"
    run_ = [str(ROOT / "scripts/windows-app.sh"), "--no-sandbox", "--disable-gpu", f"--draw-test={out}"]
    subprocess.run(run_, env=os.environ | {"HOME": str(tmp_path)}, capture_output=True, timeout=50, check=True)
    said = out.read_text()
    assert said.endswith("done\n") and "gpu_compositing: " in said and "FAILED" not in said
    assert len(re.findall(r"^not known here", said, re.M)) == 14  # it is Windows that knows


@pytest.mark.skipif(
    not os.environ.get("ELECTRON") or sys.platform == "win32", reason="needs ELECTRON=/path/to/electron"
)
def test_colleo_ends_when_it_is_told_to(tmp_path):
    """`Colleo.exe --quit` left it running, behind a message about an object that has been destroyed."""
    env = os.environ | {"HOME": str(tmp_path), "COLLEO_USER_DATA": str(tmp_path / "u"), "COLLEO_UI_DEBUG": "1"}
    env |= {f"XDG_{k}_HOME": str(tmp_path / k) for k in ("CONFIG", "DATA", "STATE")}
    start = [str(ROOT / "scripts/windows-app.sh"), "--no-sandbox", "--disable-gpu"]
    log = tmp_path / "log"
    with log.open("w") as f:
        app_ = subprocess.Popen([*start, "--settings"], env=env, stdout=f, stderr=f, start_new_session=True)
    try:
        end = time.monotonic() + 20
        while not list(tmp_path.glob("CONFIG/*/*.json")) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(3)
        assert app_.poll() is None, log.read_text()[-2000:]
        subprocess.run([*start, "--quit"], env=env, capture_output=True, timeout=20)
        assert app_.wait(7) == 0  # before the shell gives up waiting for the rest of the app
        assert "has been destroyed" not in log.read_text() and "Uncaught" not in log.read_text()
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(app_.pid, 9)
