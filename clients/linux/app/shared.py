"""What the Ubuntu and the Windows app do alike around `core.App`: what the
pages say and show, where the bar and the dialogue go, the brain and the client,
drawings, the tray's words. No toolkit: the class that has the windows
(`colleo_app.Ui`) adds them, and

- `every(ms, fn)` calls `fn` until it says no, `unschedule(id)` ends that,
  `timer(seconds, fn)` calls it once, `later(fn, *args)` as soon as it can;
- `to_ui(x, y)` turns the client's units into the windows' own, and `places()`
  lists the windows of other programs, the front one first: (id, [x, y, w, h])
  in the client's units.
"""

import json
import mimetypes
import os
import platform
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote

import computer
import core
import desktop
import disclosure
import ink
import models
import plans
import report
import store
import team_windows
import voices
import words

HERE = Path(__file__).resolve().parent
UI = HERE / "ui"
CSP = (
    "default-src 'none'; script-src colleo:; style-src colleo:; img-src colleo: blob: data:; connect-src colleo:; "
    "media-src colleo: blob:; form-action 'none'; base-uri 'none'"
)
PAGES = {
    "hud": ("base.js", "symbols.js", "hud.js"), "dialogue": ("base.js", "symbols.js", "faces.js", "pick.js", "dialogue.js"),
    "draw": ("base.js", "symbols.js", "faces.js", "surface.js", "draw.js"),
    "windows": ("base.js", "symbols.js", "faces.js", "pick.js", "setup.js", "windows.js"),
    "team": ("base.js", "symbols.js", "faces.js", "surface.js", "motion.js", "pick.js", "stage.js", "team.js"),
}  # fmt: skip
SHARING_RESTARTED = "Your desktop's sharing service restarted, so Colleo stopped. Ask again to go on."  # src/lib.rs
KEYS = ("talk", "open", "call", "walkie", "stop")  # the shortcuts a person can choose
BAR = (728, 10 + 57 + 4 * 67 + 48)  # 10: under the desktop's bar, which no window may cover
HANDS = (460, 84)  # the pill that says a phone has the mouse
TALK = (512, 760)  # the dialogue's page; the bubble and the capsule are in the 400 at its right
NOTE = (306, 560)
PLAN = 640  # how high the plan card can be
TITLES = {
    "note": "Colleo plan progress", "island": "Colleo project", "bubbles": "Messages from your team", "frame": "Screen in use",
    "browsing": "Colleo's browser", "browsed": "Colleo's browser",
}  # fmt: skip
TRACKING = (
    (9, 0.05),
    (10, 0.03),
    (10.5, -0.05),
    (11, -0.05),
    (12, -0.07),
    (12.5, -0.15),
    (13, -0.24),
    (14, -0.27),
    (15, -0.35),
    (17, -0.52),
    (20, -0.8),
    (24, -0.97),
    (28, -1.09),
    (34, -1.55),
    (64, -1.9),
)
WIDER = 0.23


def tracked(css):
    """The style sheet with a letter spacing beside every font size and weight (see app.css)."""

    def spacing(size):
        low = max((x for x in TRACKING if x[0] <= size), default=TRACKING[0])
        high = min((x for x in TRACKING if x[0] >= size), default=TRACKING[-1])
        part = (size - low[0]) / (high[0] - low[0]) if high[0] > low[0] else 0
        return low[1] + (high[1] - low[1]) * part

    def beside(m):
        size, weight = m["size"] or m["both"], m["weight"] or m["heavy"] or (m["both"] and "400")
        z = f"; --z: {spacing(float(size)):.3f}px" if size else ""
        return m[0] + z + (f"; --w: {WIDER if int(weight) >= 500 else 0}px" if weight else "")

    return re.sub(
        r"font-size: (?P<size>[\d.]+)px|font-weight: (?P<weight>\d+)|font: (?:(?P<heavy>\d{3}) )?(?P<both>[\d.]+)px[^;}]*",
        beside,
        css,
    )


def page_html(page):
    scripts = "".join(f'<script src="colleo://ui/{s}"></script>' for s in PAGES[page])
    sheet = {"team": "team.css", "windows": "setup.css"}.get(page)
    more = f'<link rel="stylesheet" href="colleo://ui/{sheet}">' if sheet else ""
    return f'<!doctype html><html><head><meta charset="utf-8"><title>Colleo</title><link rel="stylesheet" href="colleo://ui/app.css">{more}</head><body>{scripts}</body></html>'


def ease(t, on):
    """How far it is after the part `t` of the time: quick at first when it comes (.22 1 .36 1), even when it goes (.4 0 .6 1)."""
    x1, y1, x2, y2 = (0.22, 1, 0.36, 1) if on else (0.4, 0, 0.6, 1)
    low, high = 0.0, 1.0
    for _ in range(12):
        m = (low + high) / 2
        low, high = (m, high) if 3 * (1 - m) ** 2 * m * x1 + 3 * (1 - m) * m * m * x2 + m**3 < t else (low, m)
    m = (low + high) / 2 if 0 < t < 1 else t
    return 3 * (1 - m) ** 2 * m * y1 + 3 * (1 - m) * m * m * y2 + m**3


def read_version():
    init = Path(ink.brain_module("commands").__file__).parent / "__init__.py"
    m = re.search(r'__version__ = "([^"]+)"', init.read_text(encoding="utf-8"))
    return m[1] if m else "0"


class Port(core.Port):
    """The core's hands (core.Port)."""

    def __init__(self, ui):
        self.ui = ui

    def send(self, op):
        self.ui.send(op)

    def start_brain(self, spec, options, done, keys=True):
        self.ui.start_brain(spec, options, done, keys)

    def stop_brain(self):
        self.ui.stop_client()
        self.ui.brain.stop_soon()

    def later(self, seconds, fn):
        return self.ui.timer(seconds, fn)

    def changed(self):
        self.ui.changed()

    def stop_keys(self):
        return self.ui.stop_keys()

    def can_add_stop_key(self):
        return self.ui.here.can_add_stop_key

    def front_app(self):
        return self.ui.front_app()

    def front_later(self, then):
        waiting = self.ui.front_waits
        if waiting is not None:
            waiting.append(then)
        return waiting is not None

    def draw(self, e):
        self.ui.draw(e)

    def bring_forward(self, pid):
        self.ui.bring_forward(pid)

    def fly(self, x, y):
        self.ui.agent_cursor = [x, y]
        self.ui.ripple.go(*self.ui.to_ui(x, y))

    def notify(self, title, text, sound=False):
        self.ui.notify(title, text)
        if sound:
            self.ui.teamwork.sound("asks")

    def focus_back(self):
        self.ui.focus_back()

    def speak(self, text):
        s = self.ui.settings
        key = self.ui.keyring.keys.get("OPENAI_API_KEY", "") if s["voiceEngine"] == "openai" else ""
        self.ui.voice.say(text, self.ui.say.code, key)

    def voice(self, pcm):
        self.ui.speaker.play(computer.base64.b64decode(pcm))

    def quiet(self):
        self.ui.voice.stop()

    def microphone(self, on, why):
        self.ui.microphone(on, why)

    def page(self, message):
        self.ui.to_team(message)

    def browsed(self, d):
        self.ui.stage.arrived(d) if d else self.ui.stage.lost()

    def desk(self, d):
        self.ui.teamwork.desk(d)

    def desk_send(self, who, kind, data):
        desk = self.ui.teamwork.desks.get(who)
        if desk:
            desk.client.send({"op": "send", "kind": kind, "data": data})

    def colleague_voice(self, text, who, voice, seat):
        self.ui.teamwork.voices.say(text, who, voice, seat, self.ui.say.code)

    def colleagues_quiet(self):
        self.ui.teamwork.voices.stop()

    def colleagues_busy(self):
        return self.ui.teamwork.voices.busy

    def hear(self, pcm, done):
        self.ui.teamwork.hear(pcm, done)

    def sound(self, name):
        self.ui.teamwork.sound(name)

    def idle(self):
        return self.ui.teamwork.idle()

    def open_window(self, name):
        self.ui.open_window(name)

    def close_window(self, name):
        if name in self.ui.windows:
            self.ui.windows[name].closed()

    def keys(self):
        return tuple(self.ui.keyring.keys)

    def key(self, name):
        return self.ui.keyring.keys.get(name, "")

    def work(self, fn, done):
        def run():
            try:
                said = fn()
            except Exception as e:  # noqa: BLE001 - the page must not wait for ever
                print(f"colleo: {type(e).__name__}: {e}", file=sys.stderr)
                said = None
            self.ui.later(done, said)

        threading.Thread(target=run, daemon=True).start()

    def sign_in(self, cli, started, page, done):
        self.work(
            lambda: plans.sign_in(cli, lambda url: self.ui.later(page, url), lambda *how: self.ui.later(done, *how)),
            started,
        )

    def folder(self):
        return store.data_dir()

    def come_forward(self):
        for name in ("setup", "settings"):
            if name in self.ui.windows:
                return self.ui.windows[name].present()

    def setting(self, key, value):
        self.ui.setting(key, value)


class Ripple:
    """The small circle where Colleo acted (BuddyModel.swift, Flight.swift): it comes when the hand would be there."""

    SIZE = 52

    def __init__(self, ui):
        self.ui = ui
        self.view = ui.float("draw", "ripple", (self.SIZE, self.SIZE), through=True)
        self.at = None
        self.timers = []

    def go(self, x, y):
        a = self.at or self.ui.pointer()
        self.at = x, y
        for timer in self.timers:
            self.ui.unschedule(timer)
        far = ((a[0] - x) ** 2 + (a[1] - y) ** 2) ** 0.5
        self.timers = [self.ui.every(int(1000 * min(1.2, max(0.55, far / 900))), self.land)]

    def land(self):
        x, y = self.at
        self.view.move(round(x - self.SIZE / 2), round(y - self.SIZE / 2))
        self.view.page.call("show", {})
        self.view.show()
        self.timers = [self.ui.every(600, self.gone)]
        return False

    def gone(self):
        self.timers = []
        self.view.show(False)
        return False


class Shared(team_windows.TeamPages):
    no_team = "Colleagues need a newer Linux kernel."  # why the brain has none here

    def arrange(self):
        a = self.teamwork.shared().get_workarea()
        self.edge = a.x + a.width
        self.work = a
        self.place_bar()
        self.place_talk()
        self.hands.move(a.x + (a.width - HANDS[0]) // 2, a.y + a.height - HANDS[1])
        self.pip.place()
        area = self.everywhere()
        self.canvas.resize(area.width, area.height)
        self.canvas.move(area.x, area.y)
        self.tell_windows()
        self.changed()

    def bar_place(self, x, orb):
        """Where the bar's window goes for `x`: just under the desktop's own bar, 8 points from the edges at least.

        Under the project's island: that has the height of the Mac's menu bar, which no window covers here."""
        a, island = self.area_at(x + BAR[0] / 2, self.hud.place[1] + 60), self.teamwork.floating.get("island")
        low = max((island.place[1] + r[1] + r[3] for r in island.rects), default=0) if island and island.shown else 0
        left, wide = ((BAR[0] - 54) // 2, 54) if orb else (44, 640)
        x = min(max(x, a.x - left + 8), max(a.x - left + 8, a.x + a.width - left - wide - 8))
        return int(x), max(a.y, low + 4) if (a.x, a.y) == (self.work.x, self.work.y) else a.y

    def peek(self, on):
        """The dialogue comes and goes softly; a result stays there for a moment (updateIndependentDialogueWindow in main.swift)."""
        if self.leaving:
            self.unschedule(self.leaving)
            self.leaving = 0
        if on:
            self.talk.fade(True, 0.2)
        elif self.talk.wanted and self.app.companion == "done" and self.app.reset:

            def go():
                self.leaving = 0
                self.talk.fade(False)
                return False

            self.leaving = self.every(2200, go)
        else:
            self.talk.fade(False)

    leaving = 0

    def place_bar(self):
        """In the middle at the top, or where the user left the orb (syncPanelFrameToTopBar in main.swift)."""
        if self.dragging:
            return
        saved, a = self.settings["orbX"], self.work
        x = saved if isinstance(saved, (int, float)) else a.x + (a.width - BAR[0]) // 2
        at = self.bar_place(x, not self.wide)
        if at != self.hud.place:
            self.hud.move(*at)

    wide, dragging = False, None  # the bar is open; what the user moves now

    def place_talk(self):
        """At the top right or where the user left it, beside the note, which has the corner (dialogueFrame in main.swift)."""
        if self.dragging is self.talk:
            return
        saved = self.settings["dialogue"]
        if isinstance(saved, list) and len(saved) == 2 and all(isinstance(n, (int, float)) for n in saved):
            x, y = saved
        else:
            x, y = self.work.x + self.work.width - TALK[0] + 18, self.work.y + 6
        a, card = self.area_at(x + TALK[0] - 200, y + 40), self.plan_shown
        size = TALK if card else (400, 184)
        empty = TALK[0] - size[0]  # the left of the window, while there is no card
        y = min(max(y, a.y - 24), a.y + a.height - 60)
        if card and y + PLAN > a.y + a.height:
            y = max(a.y, a.y + a.height - PLAN)
        x = min(max(x, a.x - 36 - empty), a.x + a.width - TALK[0] + 200)
        n = self.note
        if n.shown and n.rects:
            left = n.place[0] + min(r[0] for r in n.rects) - 16
            top, low = n.place[1], n.place[1] + max(r[1] + r[3] for r in n.rects) + 22
            high = PLAN if card else size[1]
            if x + TALK[0] - 36 > left and x + empty + 36 < n.place[0] + NOTE[0] and y < low and y + high > top:
                x = left - TALK[0] + 36
        # On a narrow display the orb or the bar is where the note leaves room: then it goes left of that, in the
        # same row, so it covers no more of the app than they do; under it when there is no room either.
        bar = [(b[0] + self.hud.spot[0], b[1] + self.hud.spot[1], b[2], b[3]) for b in self.hud.rects]
        if self.hud.shown and saved is None:
            for bx, by, bw, bh in sorted(bar, key=lambda b: b[1]):
                if bx < x + TALK[0] - 30 and bx + bw > x + empty + 30 and by < y + 60 and by + bh > y + 20:
                    left = bx - 12 - (TALK[0] - 36)
                    if left + empty + 36 >= a.x + 8:
                        x = left
                    else:
                        y = by + bh - 14
        if (int(x), int(y)) != self.talk.place:
            self.talk.move(x, y)

    plan_shown = False

    def set_words(self):
        own = UI.parent / "lang"  # the package's copy: the brain's wheel has none
        folder = own if own.is_dir() else UI.parents[3] / "src/colleo/lang"
        have = {p.stem for p in folder.glob("*.json")}
        code = words.pick(self.settings["language"], words.system_languages(), have)
        self.say = words.Words(code, (folder, UI / "lang"))

    def word_message(self):
        w = self.say
        return {
            "code": w.code, "rtl": w.code in words.RIGHT_TO_LEFT, "table": w.table(),
            "here": words.computer(w.code),
        }  # fmt: skip

    def resource(self, host, path):
        if host == "ui":
            page = path.removesuffix(".html")
            if page in PAGES:
                return page_html(page).encode(), "text/html"
            file = UI / path
            if file.parent == UI and file.is_file():
                if file.suffix == ".css":
                    return tracked(file.read_text(encoding="utf-8")).encode(), "text/css"
                return file.read_bytes(), mimetypes.guess_type(path)[0] or "text/plain"
        elif host == "app":
            worker = Path(ink.brain_module("commands").__file__).parent / "phone/worker"
            names = {
                "": ("app.html", "text/html"), "app.html": ("app.html", "text/html"), "app.css": ("app.css", "text/css"),
                "words.txt": ("words.txt", "text/plain"),
                "icon.png": ("icon.png", "image/png"),
            }  # fmt: skip
            if path == "app.js":
                return words.for_team_page(
                    (worker / "app.js.txt").read_text(encoding="utf-8"), self.say.code
                ).encode(), "text/javascript"
            if path in names:
                return (worker / names[path][0]).read_bytes(), names[path][1]
            file = self.files.get(path.removeprefix("file/"))
            if path.startswith("board/") and self.teamwork.allowed(unquote(path.removeprefix("board/"))):
                file, path = unquote(path.removeprefix("board/")), "file/"
            if path.startswith("file/") and file and Path(file).is_file():
                return Path(file).read_bytes(), mimetypes.guess_type(file)[0] or "application/octet-stream"
        return None, ""

    def heard(self, view, value):
        try:
            m = json.loads(value.to_string())
        except ValueError:
            return
        a = m.pop("a", "")
        own = getattr(self, "ui_" + a, None)
        if own:
            own(view, **m)
        elif a:
            self.app.do({"a": a, **m})

    def ui_loaded(self, view):
        view.page.loaded()
        self.sent.pop(view, None)
        self.records = None if self.records is view else self.records
        view.page.call("words", self.word_message())
        if hasattr(view, "framed"):
            view.tell_frame()
        else:
            view.page.call("shift", *view.shift)
        self.push()
        if view in self.bars:
            view.take_keyboard()

    def ui_frame(self, view, does):
        if getattr(view, "framed", False):
            view.frame(does)

    def ui_rects(self, view, rects):
        view.rects = [[int(n) for n in r] for r in rects]
        view.shape()
        if view in (self.note, self.hud):
            self.place_talk()
        if view is self.teamwork.floating.get("island"):
            self.place_bar()
        self.tell_windows()

    def ui_preview_size(self, _view):
        self.pip.toggle()
        self.changed()

    def ui_preview_take(self, _view):
        if self.pip.expanded and not self.app.hands_on:
            self.pip.toggle()
        self.app.do({"a": "preview_take"})

    def ui_preview_nudge(self, view, on):
        """Its field needs the keyboard, and gives it back."""
        if on:
            view.take_keyboard()
        elif view.window.get_accept_focus():
            view.leave_keyboard()
            self.focus_back()

    def ui_drag(self, view, click=None):
        """The user holds something that moves. `click`: what it does when they let go without moving it."""
        moved = False
        if view is self.preview:
            self.pip.start_drag(self.pressed_at(view))
            self.every(16, self.pip.dragged)
        elif (
            view in (self.hud, self.talk, self.hands, self.stage.small)
            or view in self.bars
            or self.teamwork.desk_of(view)
        ):
            first, place = self.pressed_at(view), view.place
            self.dragging = view

            def follow():
                nonlocal moved
                down = self.button_down()  # first: the last of the way comes with the release
                x, y = self.pointer()
                x, y = x - first[0], y - first[1]
                if not moved and x * x + y * y < 16:  # a click that shook
                    pass
                elif view is self.hud:
                    # Along the top of the screen; up and down it only gives a little.
                    x, rest = self.bar_place(place[0] + x, True)
                    moved = True
                    view.move(x, min(max(place[1] + y, rest - 4), rest + 26))
                else:
                    moved = True
                    view.move(place[0] + x, place[1] + y)
                if down:
                    return True
                self.dragging = None
                if not moved:
                    if click:
                        self.app.do({"a": click})
                elif view is self.hud:
                    self.settings.set("orbX", view.place[0])
                    self.place_bar()
                elif view is self.talk:
                    self.settings.set("dialogue", list(view.place))
                return False

            self.every(16, follow)

    def ui_typing(self, _view):
        self.talk.take_keyboard()

    def ui_menu(self, view):
        self.fill_menu(self.menu_rows())
        self.pop_up(self.menu, view)

    def ui_close(self, view):
        view.closed()

    def ui_pane(self, _view, id):  # noqa: A002 - the page's own names
        if id == "phone":
            self.app.team_command("phone.show")
        elif id == "memory":
            self.app.team_command("memory.list")
        elif id in ("safety", "voice", "models"):
            self.look_around()

    def ui_drop(self, _view, id):  # noqa: A002
        self.board.drop(id)
        self.push_board()

    def ui_copy(self, _view, text):
        self.app.port.copy(text)

    def ui_link(self, _view, url):
        self.open_link(url)

    def ui_history(self, _view):
        self.open_window("history")

    def ui_setup(self, _view):
        self.app.settings.set("onboardingStep", "agent")
        self.open_window("setup")

    def ui_step(self, _view, step, forward=False):
        """The wizard's next page. With everything allowed already, that one has nothing left to do."""
        if step == "permissions" and forward and all(p["ok"] for p in self.here.permissions(self.mics, self.say)):
            step = "voice"
        self.app.act_step(step)
        self.look_around()
        self.changed()

    key_check = None  # the key being asked about, or what its company said

    def ui_key_check(self, _view, provider, value, anyway=False):
        """Ask the company whether the key works (one free request), then keep it."""
        name, vendor, account, _, _ = models.provider(provider)
        value = value.strip()
        if not account or not value:
            return

        def said(verdict):
            if self.key_check is not now:
                return  # another provider or key by now
            verdict = verdict or "unreachable"
            saved = anyway or verdict in plans.SAVES
            now.update(state="done", saves=saved, verdict=verdict, words=self.say(plans.VERDICTS[verdict]))
            if saved:
                self.ui_key(None, account, value)
            self.changed()

        self.key_check = now = {"provider": name, "state": "checking"}
        if anyway:
            return said("notVerified")
        self.app.port.work(lambda: plans.check_key(vendor, value), said)
        self.changed()

    def ui_key_forget(self, _view):
        self.key_check = None
        self.changed()

    def ui_setup_done(self, _view):
        self.app.change("onboarded", True)
        self.settings.set("pickedForMe", False)  # seen and kept: from now on only the user changes it
        self.app.change("onboardingStep", "")
        self.app.end_wizard()
        if "setup" in self.windows:
            self.windows["setup"].closed()
        self.app.do({"a": "open"})

    def ui_key(self, _view, name, value):
        if name in models.KEYS:
            why = self.keyring.save(name, value.strip())
            if why:
                self.app.show_problem(f"The key is kept only until Colleo ends: {why}")
            self.app.key_changed(name, bool(value.strip()))
            self.changed()

    def ui_login(self, _view, on):
        self.here.login(on)
        self.changed()

    def ui_speech(self, _view, what, id=""):  # noqa: A002
        if what == "install":
            self.speech.install(id)
        elif what == "cancel":
            self.speech.cancel()
        else:
            self.speech.remove(id)
            if self.settings["speechModel"] == id:
                self.app.change("speechModel", "")
        self.speech_changed(None)

    def ui_browser(self, _view, what, **more):
        self.browser.do(what, **more)

    def ui_rooms(self, _view, what, **more):
        self.sandboxes.do(what, **more)

    def ui_team_window(self, _view):
        self.open_window("dashboard")

    def ui_team_app(self, _view):
        self.open_team()

    def ui_test_voice(self, _view):
        self.app.port.speak(self.say("Found one result: Jev Lindqvist."))

    def ui_update(self, _view):
        self.updates.step()

    def ui_update_back(self, _view):
        self.updates.ask_back()

    def ui_report(self, _view):
        s, app = self.settings, self.app
        account = models.provider(s["provider"])[2]
        keys = self.keyring.keys
        allowed = [(p["name"], "on" if p["ok"] else "off") for p in self.here.permissions(self.mics, words.Words())]
        facts = [
            ("App", self.version), ("System", platform.platform()), *self.system_facts(),
            ("Mode", f"{app.mode}, capture: {s['captureMode']}"),
            ("Model", f"{s['provider']} / {s['model']}, key: "
                      + ("not-needed" if not account else "saved" if account in keys else "missing")),
            ("Brain", f"{app.status} ({app.note or '-'}) at {self.brain.url}"), *allowed,
            ("Capture", app.capture_problem or "works"), ("Shortcuts", app.shortcut_note or "all work"),
        ]  # fmt: skip
        last = next(iter(app.history.tasks), None)
        if last:
            long = (last.get("ended") or time.time()) - last["started"]
            last = (last["state"], last["mode"], len(last.get("steps", [])), long)
        logs = []
        for path in (computer.log_path(), computer.log_path().with_suffix(".1.log")):
            try:
                logs.append((path.name, path.read_bytes()[-65536:].decode("utf-8", "replace")))
            except OSError:
                continue
        app.port.copy(report.make(facts, last, app.answer if app.problem else "", logs, keys.values()))
        self.reported = True
        self.changed()

    def changed(self):
        """Redraw once, after everything that is happening now."""
        if self.started and not self.queued:
            self.queued = True
            self.when_idle(self.push)

    def give(self, view, state):
        if view.page.ready and self.sent.get(view) != state:
            self.sent[view] = state
            view.page.call("show", state)

    def make_way(self):
        """A task in Drive clicks where our windows are only when they are gone: no desktop here says which one covers which."""
        busy = self.app.current or self.app.companion in ("thinking", "working")
        working = bool(busy) and self.app.mode == "drive"
        if working and not self.working:
            for view in self.windows.values():
                view.window.iconify()
        self.working = working

    def push(self):
        self.queued = False
        self.make_way()
        if not self.started:
            return False
        s, v = self.settings, self.app.view()
        if v["bound"]:
            v["bound"] = self.titles.get(self.app.bound_pid or (self.app.front or (0, 0))[1], v["bound"])
        v["callKey"] = s["call"] and desktop.shown(s["call"])
        self.give(self.hud, v)
        for bar in self.bars:
            self.give(bar, {**v, "bar": True, "prompt": None})
        self.wide = v["bar"]
        self.rest(v)
        asked = self.app.desk_open
        v["desk"] = asked and not self.asking and not self.app.in_wizard and self.app.desk_card or ""
        self.give(self.talk, v)
        self.focus(v)
        # Nothing over the desktop's own dialog: on a small display its Share button is right there.
        talk = bool(v["desk"] or v["dialogue"] and (v["prompt"] or not asked))
        self.plan_shown = bool(v["planCard"]) and not v["prompt"]
        plan = self.app.plan
        project = self.app.followed
        # For big work only; a proposal dropped in review never became work to follow.
        note = bool(s["showPlanNote"]) and bool(
            project
            or plan
            and len(plan["steps"]) > 2
            and plan["state"] not in ("asking", "review", "drafting")
            and (plan["state"] not in ("done", "stopped") or any(x["status"] != "pending" for x in plan["steps"]))
        )
        left = self.work.x + self.work.width - NOTE[0]
        self.note.show(note and not asked and self.stage.edge() <= left)  # never over its Done button
        self.note.move(left, self.work.y)
        self.place_talk()
        self.peek(talk)
        if self.note.shown:
            others = [p for p in self.app.projects_on if p is not project][:3]
            self.give(
                self.note, {"plan": plan, "run": v["run"], "project": project, "others": others, "people": v["people"]}
            )
        self.pip.update()
        if self.preview.shown:
            self.give(self.preview, self.pip.state(v))
        if self.app.hands:
            self.give(self.hands, {"name": self.app.hands})
        self.hands.show(bool(self.app.hands))
        self.teamwork.update()
        self.place_bar()
        if any(name in self.windows for name in ("settings", "setup", "disclosure")):
            state = self.settings_state()
            for name in ("settings", "setup", "disclosure"):
                if name in self.windows:
                    self.give(self.windows[name], state)
        if "history" in self.windows:
            self.give(self.windows["history"], {"tasks": self.app.history.tasks})
        self.set_tray(v)
        return False

    agent_cursor = None  # where Colleo acted last, on the screen

    def rest(self, v):
        """Nothing to show: the orb goes back into the tray, a result after a moment (main.swift, updateSpotlightVisibility)."""
        needed = v["bar"] or v["voice"] or v["orb"] in ("listening", "thinking", "working", "waiting", "paused")
        result = self.app.companion in ("done", "error") and self.app.reset
        now = needed or self.tray is None or not self.tray.get_property("connected")
        if self.resting and (now or result is not self.resting[1]):
            self.unschedule(self.resting[0])
            self.resting = None
        if now or result and result is not self.seen_result:
            self.hud.fade(True)
            self.hud.page.call("rise", False)
        if not now and self.hud.wanted and not self.resting:

            def go():
                self.resting = None
                self.hud.fade(False, 0.22)
                self.hud.page.call("rise", True)
                return False

            self.resting = self.every(2200 if result else 140, go), result
        self.seen_result = result

    resting = seen_result = None

    def left_bar(self):
        """A click somewhere else closes the bar. What was typed stays in it."""
        a = self.app
        if a.expanded and not self.hud.window.is_active() and not (a.listening or a.live or a.prompt or a.consent):
            a.expanded = False
            self.push()
        return False

    def ui_new_window(self, _view):
        bar = self.float("hud", "extra", BAR, types=True)
        bar.window.set_title(self.say("Colleo bar"))
        self.bars.append(bar)
        a = self.work
        bar.move(a.x + (a.width - BAR[0]) // 2, a.y + 114 + 70 * len(self.bars))
        bar.show()

    def ui_shut(self, view):
        if view in self.bars:
            self.bars.remove(view)
            self.sent.pop(view, None)
            view.show(False)
            self.later(view.window.destroy)

    def ui_quit(self, _view):
        self.finish()

    def focus(self, v):
        """The bar has the keyboard while it is open or asks something; otherwise it never takes it."""
        q = v["prompt"]
        wants = v["bar"] and not v["voice"] or bool(q)
        if wants and v["focus"] != self.focused:
            self.focused = v["focus"]
            self.hud.take_keyboard()
        elif not wants and self.hud.window.get_accept_focus():
            self.hud.leave_keyboard()
        if not v["dialogue"] and self.talk.window.get_accept_focus():
            self.talk.leave_keyboard()

    focused = 0

    def settings_state(self):
        w = self.say
        phone = self.app.phone
        code = phone and phone.get("code")
        if code and code != self.qr_code:
            self.qr_code = code
            self.qr = desktop.qr(f"{phone['url']}/app#code={code}" if phone.get("hosted") else phone.get("url") or "")
        team = self.app.team
        if self.app.status == "connected" and team is None and self.app.ready.get("team") is False:
            team = {"unavailable": w(self.no_team)}
        return {
            **self.app.settings_view(), "team": team, "login": self.here.autostart.exists(), "version": self.version,
            "languages": [[c, n] for c, n in words.NAMES], "microphones": self.mics, "apps": self.running_apps,
            "permissions": self.here.permissions(self.mics, w), "stopKey": self.stop_keys(),
            "reserved": self.reserved, "update": self.updates.view(), "reported": self.reported, "pane": "general", "disclosure": self.disclosure(), "sharing": self.sharing(), "shareKept": self.share_kept(), "ownScreen": self.own_screen_here, "sendsTo": self.sends_to(), "keyCheck": self.key_check,
            "qr": self.qr if code else None, "browser": self.browser.view(), "sandboxes": self.sandboxes.view(w),
            "screens": self.teamwork.screen_list(), "voices": self.voice_list, "sharedScreen": self.teamwork.unshared(), "teamProblem": self.app.team_problem and w(self.app.team_problem),
        }  # fmt: skip

    qr_code, qr = None, None
    own_screen_here = False  # whether Colleo can work on a screen of its own on this system

    def share_kept(self):
        """Whether the desktop remembers what the user shares."""
        return False

    def sends_to(self):
        """Who gets data: the brain's own list once it has said it, else by the settings."""
        if self.app.consent:
            return self.app.consent["names"]
        if self.app.status == "connected":
            return self.app.ready.get("recipients") or []
        name = self.settings["provider"]
        if models.provider(name)[1] in ("ollama", "fake"):
            return []
        return [
            {models.CHATGPT: "OpenAI", models.AGY: "Google", models.HOSTED: "Colleo and OpenRouter"}.get(name, name)
        ]

    @property
    def voice_local(self):
        """What the brain says it does with the voice, else what it will do by the settings."""
        return self.app.ready.get("voice_local") if self.app.status == "connected" else self.app.voice_stays

    def disclosure(self):
        return disclosure.first_run(self.sends_to(), self.voice_local, self.settings["memory"], self.say)

    def sharing(self):
        """What is sent, and to whom, in one line (Disclosure.indicator)."""
        s = self.settings
        busy = self.app.orb in ("listening", "thinking", "working", "waiting")
        return disclosure.indicator(
            s["captureMode"] == "app", s["privateApp"], self.sends_to(), busy, self.voice_local, self.say
        )

    voice_list = ()

    def look_around(self):
        """What takes a moment to find out, on a thread."""

        def look():
            own = {"colleo-app", "python3", os.path.basename(sys.executable)}
            apps = sorted({a["name"] for a in computer.apps()} - own)
            mics = computer.microphones()
            heard = self.teamwork.voices.known()
            self.app.judge.look()

            def done():
                self.running_apps, self.mics = apps, mics
                own = {"en", self.say.code.split("-")[0]}
                self.voice_list = [name for name, *_ in sorted(v for v in heard if any(voices.fits(v, c) for c in own))]
                self.changed()

            self.later(done)

        threading.Thread(target=look, daemon=True).start()

    def speech_changed(self, ready):
        self.app.speech, self.app.speech_working = dict(self.speech.states), self.speech.working
        if ready:
            self.app.change("speechModel", ready)
        self.changed()

    def setting(self, key, value):
        """A setting that is about the windows."""
        if key == "language":
            self.set_words()
            self.app.words = self.say
            for view in [
                self.hud,
                self.talk,
                self.note,
                self.preview,
                self.hands,
                self.canvas,
                self.ripple.view,
                *self.teamwork.pages_open(),
                *(v for k, v in self.windows.items() if k != "team"),
            ]:
                view.page.call("words", self.word_message())
            for view in self.team_apps():
                view.page.reload()
        if key in KEYS:
            if key in ("open", "stop") and self.here.stop_key:
                self.here.install_stop_key(self.settings["open"], self.settings["stop"])
            self.app.shortcut_note = ""
            self.stop_client()  # the next one has the new keys
            self.app.reconnect()

    def open_window(self, name):
        if name == "dashboard" and self.teamwork.focus_dashboard_screen():
            return
        if name in self.windows:
            return self.windows[name].present()
        if name in team_windows.VIEWS:
            title, size, smallest = team_windows.VIEWS[name]
            view = self.windows[name] = self.window(name, self.say(title), size, "team", smallest)
            if name == "chat" and "dashboard" in self.windows:
                self.beside(view, self.windows["dashboard"])
            if self.app.status != "connected":
                self.app.act_connect()
            return self.changed()
        self.look_around()
        title, size = {
            "settings": ("Settings", (760, 572)),
            "setup": ("Colleo", (720, 760)),
            "history": ("History", (780, 552)),
            "disclosure": ("What Colleo sends", (480, 282)),
        }[name]
        self.windows[name] = self.window(name, self.say(title), size)
        if name == "setup":
            self.app.act_step(self.settings["onboardingStep"] or "agent")

    def open_team(self):
        """The phone app, here: everything a phone sees, on this computer."""
        if "team" in self.windows:
            return self.windows["team"].present()
        self.windows["team"] = self.window("team", self.say("Your team"), (1100, 760), "app")
        if self.app.status != "connected":
            self.app.act_connect()

    def team_apps(self):
        """Every window with the phone app in it."""
        filled = [v for role, v in self.teamwork.filled.values() if role == "control"]
        return [self.windows["team"], *filled] if "team" in self.windows else filled

    def window_closed(self, name):
        view = self.windows.pop(name, None)
        self.sent.pop(view, None)
        self.teamwork.watching.pop(view, None)
        self.stage.gone(view)
        if name == "setup":
            self.app.end_wizard()
        if name == "disclosure" and self.app.agreeing:
            self.app.act_agree(False)
        self.changed()

    def team_heard(self, view, value):
        try:
            m = json.loads(value.to_json(0))
        except ValueError:
            return
        if not isinstance(m, dict):
            return
        kind = m.get("t")
        if kind == "open":
            view.page.loaded()
        if kind == "talk":
            self.app.do({"a": "talk", "on": m.get("on") is True, "why": "walkie"})
        elif kind == "file":
            self.keep_file(m)
        elif kind in ("open", "do", "frame"):
            self.app.team_command("phone.local", text=json.dumps(m))

    def keep_file(self, m):
        """A drawing on its way to the board: only a name the page may make up, only into the inbox."""
        name = m.get("name")
        if not self.inbox or not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg)", name):
            return
        try:
            data = computer.base64.b64decode(str(m.get("data", "")).rpartition(",")[2], validate=True)
            self.inbox.mkdir(parents=True, exist_ok=True, mode=0o700)
            (self.inbox / name).write_bytes(data)
        except (ValueError, OSError):
            pass

    def to_team(self, message):
        if message is None:  # a new session: ask for everything again
            if any(v.page.ready for v in self.team_apps()):
                self.app.team_command("phone.local", text=json.dumps({"t": "open"}))
            return
        message = dict(message)
        files = message.get("files")
        if isinstance(files, dict):
            self.files.update(files)
            message["files"] = list(files)
        if isinstance(message.get("inbox"), str):
            self.inbox = Path(message.pop("inbox"))
        for view in self.team_apps():
            view.page.call("fromMac", message)

    def shortcuts(self):
        return [(k, self.settings[k]) for k in KEYS if self.settings[k]]

    def stop_client(self):
        """End the session at once; the client stays for its shortcuts."""
        if self.client:
            self.client.close()
            self.client = None
            self.start_client()

    records = None  # the window where Settings waits for new keys
    kept_back = frozenset()  # shortcuts whose press went there instead

    def ui_recording(self, view, on):
        self.records = view if on else None

    def recorded(self, e):
        """The desktop hands Colleo the keys that are its shortcuts already, so the page that waits for keys never
        sees them. It is told here, and they do nothing else. The stop keys stop all the same."""
        view, name = self.records, {"colleo-alt-stop": "stop"}.get(e["id"], e["id"].removeprefix("colleo-"))
        if not e["down"]:
            mine = name in self.kept_back
            self.kept_back -= {name}
            return mine
        if view not in self.windows.values():
            return False
        if not (view.active if hasattr(view, "active") else view.window.is_active()):
            return False
        view.page.call("recorded", self.settings[name])
        if name == "stop":
            return False
        self.kept_back |= {name}
        return True

    def from_client(self, client, e):
        if client is not self.client:
            return
        kind = e.get("event")
        if kind == "peek":
            self.teamwork.show_picture("colleo", e)
            return self.pip.picture(e)
        if kind == "ready":
            self.told = None  # a new session knows nothing about our windows
            self.tell_windows()
        if kind == "log":
            return print(e["text"], file=sys.stderr)
        if kind == "shortcut" and self.recorded(e):
            return
        self.app.handle(e)

    def client_gone(self, client, error):
        if client is not self.client:
            return
        self.client = None
        if error != SHARING_RESTARTED or self.app.status in ("connected", "connecting"):
            self.app.lost(error or "Colleo's client ended.", again=False)
        now = time.monotonic()
        if now - self.client_died > 10:
            self.start_client()
        else:  # not in a loop, and not without shortcuts for good
            self.timer(10, lambda: self.client or self.start_client())
        self.client_died = now

    client_died = -60.0

    def send(self, op):
        if op["op"] == "hello":
            op = {**op, "stop_key": bool(self.here.stop_key)}
        if self.client:
            self.client.send(op)

    def start_brain(self, spec, options, done, keys=True):
        options, env = options
        keys = dict(self.keyring.keys) if keys else {}

        def start():
            why = self.brain.ensure(spec, options, env, keys)
            self.later(self.updates.brain, not why)
            self.later(done, self.brain.url, why)

        threading.Thread(target=start, daemon=True).start()

    def microphone(self, on, why):
        if self.mic:
            self.mic.close()
            self.mic = None
        self.set_level(0)
        if not on:
            return

        self.heard_at = time.monotonic()
        if not self.listens:
            self.listens = self.every(500, self.check_sound)

        def heard(pcm):
            loud = computer.level(pcm)
            self.heard_at = time.monotonic()
            self.later(self.set_level, loud)
            self.later(self.send_audio, pcm)

        def failed():
            self.later(self.app.set_state, "error", "Microphone unavailable")

        try:
            self.mic = computer.Microphone(self.settings["microphone"], why in ("live", "meeting"), heard, failed)
        except OSError:
            self.app.show_problem("The microphone needs the pulseaudio-utils package.")

    heard_at, listens = 0, 0

    def check_sound(self):
        """Warns when an open microphone gives nothing; quiet sound still arrives."""
        if not self.mic:
            self.listens = 0
            return False
        if (gone := time.monotonic() - self.heard_at) >= core.SILENT:
            self.app.silent(gone)
        return True

    def send_audio(self, pcm):
        if self.app.team_audio(pcm):
            return
        if self.mic and not self.app.muted:
            self.send({"op": "audio", "pcm": computer.b64(pcm)})

    def set_level(self, value):
        self.last_level = value if value > self.last_level else self.last_level * 0.7 + value * 0.3
        for view in (self.hud, self.teamwork.floating.get("walkie")):
            if view and view.shown:
                view.page.call("level", round(self.last_level, 2))

    def draw(self, e):
        now = time.monotonic()
        if e.get("clear"):
            self.board.clear()
        elif "pause" in e:
            self.board.pause(e["pause"])
        elif "result" in e:
            self.board.result(e["result"], now)
        elif "places" in e:
            self.board.follow({}, dict(e["places"]), self.display_at, now)
        elif "line" in e:
            goal, error = None, None
            try:
                goal = self.board.line(e, self.display_at, now, self.window_at)
            except ink.Refused as why:
                error = str(why)
            if self.client:
                self.client.send({"op": "drawn", "cmd_id": e.get("cmd_id"), "error": error})
            if goal and goal[0] >= core.OWN_SCREEN:
                self.agent_cursor = list(goal[:2])  # for the preview: it is on none of the user's screens
                self.changed()
            elif goal:
                self.ripple.go(*self.to_ui(*goal[:2]))
                self.agent_cursor = list(goal[:2])
                if self.app.mode == "drive" or self.app.run_state["takeover"]:
                    for view in self.floats():
                        view.pointer_went(*goal[:2])
                self.changed()
        else:
            return
        self.push_board()

    def push_board(self):
        now = time.monotonic()
        fading = self.board.expire(now)
        area = self.everywhere()

        def here(points, size=False):
            if points is None:
                return None
            x, y = self.to_ui(*points[:2])
            at = [x - area.x, y - area.y]
            if not size:
                return at
            right, low = self.to_ui(points[0] + points[2], points[1] + points[3])
            return [*at, right - x, low - y]

        items = [
            {
                **i, "rect": here(i["rect"], True), "anchor": here(i["anchor"]), "points": [here(p) for p in i["points"]],
                "left": None if i["until"] is None else i["until"] - now,
            }
            for i in self.board.items
        ]  # fmt: skip
        self.canvas.show(bool(items))
        screens = [[m.x - area.x, m.y - area.y, m.width, m.height] for m in self.displays()]
        at = self.pointer()
        self.canvas.page.call("show", {"items": items, "screens": screens, "pointer": [at[0] - area.x, at[1] - area.y]})
        cmds = [i["cmd"] for i in self.board.items if i["cmd"]]
        if cmds != self.followed_cmds and self.client:
            self.followed_cmds = cmds
            self.client.send({"op": "follow", "cmds": cmds})
        if (self.board.windows or self.board.moved) and not self.following:
            self.following = self.every(125, self.follow_windows)
        if self.board_timer:
            self.board_timer.cancel()
        self.board_timer = self.timer(1, self.push_board) if fading else None

    def drew(self, kind, names, by):
        self.app.send("draw.event", kind=kind, ids=names[:32], by=by)

    def window_at(self, x, y):
        for window, (left, top, w, h) in self.places():
            if left <= x < left + w and top <= y < top + h:
                return window, left, top
        return None

    def follow_windows(self):
        """Eight times a second while a window has drawings: they move with it, and go when it does."""
        now, before = time.monotonic(), len(self.board.items)
        if self.board.windows:
            places = dict(self.places())
            at = {i: tuple(places[i][:2]) if i in places else None for i in self.board.windows}
            self.board.follow(at, {}, self.display_at, now)
        if len(self.board.items) != before or now in self.board.moved.values():
            self.push_board()
        self.board.settle(now)
        if self.board.windows or self.board.moved:
            return True
        self.following = 0
        return False

    def floats(self):
        """Our windows that float above the others."""
        own = (self.hud, self.talk, self.note, self.preview, self.hands, self.canvas)
        return (*own, *self.bars, *self.teamwork.pages_open(floating=True))

    told = None
    tray_state = None

    def tray_words(self, orb):
        """What the pointer or a screen reader is told about the icon."""
        w, talk = self.say, desktop.shown(self.settings["talk"])
        mode = w("Permission mode" if self.settings["confirmRisky"] else "Auto mode")
        opens = " " + w("Press {0} to type,", desktop.shown(self.settings["open"])) if self.settings["open"] else ""
        if self.app.status == "connected":
            return w("Colleo · {0} — {1}.{2} hold {3} to talk. Right-click for the menu.", mode, self.sharing(), opens, talk)  # fmt: skip
        return w("Colleo · {0}.{1} hold {2} to talk. Right-click for the menu.", mode, opens, talk)

    def menu_rows(self):
        """First the one thing that matters now, if there is one, then always the same five."""
        a, w = self.app, self.say
        first, ask = None, a.pending_ask
        if not self.settings["onboarded"]:
            first = (w("Finish setting up…"), lambda: self.open_window("setup"))
        elif a.prompt:
            first = (w("Answer {0}…", "Colleo"), self.hud.take_keyboard)
        elif ask:
            first = (w("Answer {0}…", a.name_of(ask["who"])), lambda: a.do({"a": "team_answer", "id": ask["id"]}))
        elif a.run_state["paused"]:
            first = (w("Resume"), lambda: a.do({"a": "resume"}))
        elif a.current:
            first = (w("Pause"), lambda: a.do({"a": "pause"}))
        elif self.updates.phase == "ready":
            first = (w(self.updates.title), self.updates.step)
        return [
            *([first, None] if first else []),
            (w("Ask Colleo…"), lambda: a.do({"a": "open"})),
            (w("Hang up") if a.call else w("Start a call"), lambda: a.do({"a": "call"})),
            (w("Your team…"), lambda: self.open_window("dashboard")),
            (w("Settings…"), lambda: self.open_window("settings")),
            (w("Quit Colleo"), self.finish),
        ]

    def finish(self):
        self.started = False
        if self.mic:
            self.mic.close()
        self.voice.stop()
        self.browser.cancel()
        self.sandboxes.cancel()
        self.teamwork.stop()
        if self.client:
            self.client.close()
        self.brain.stop()
        self.quit()
