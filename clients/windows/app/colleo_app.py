"""Colleo for Windows: the Mac app's interface, with the Ubuntu app's pages.

`shell/main.js` (Electron) has the windows, the tray and the sound; it starts
this program and passes on what the pages say. `core.App` decides, the client
(`colleo-windows app`) does the capture, the input and the safety rules, and the
brain plans. All of it runs on the Python that comes with Colleo.
"""

import base64
import hashlib
import json
import os
import shutil
import sys
import threading
from pathlib import Path

import_root = str(Path(__file__).resolve().parent)
if import_root not in sys.path:
    sys.path.insert(0, import_root)  # -I leaves the script's own folder out

import parts  # noqa: E402, I001 - first: it says where the shared part is
import browser_plugin  # noqa: E402
import browser_stage  # noqa: E402
import computer  # noqa: E402
import core  # noqa: E402
import desktop  # noqa: E402
import ink  # noqa: E402
import models  # noqa: E402
import preview  # noqa: E402
import sandboxes  # noqa: E402
import shared  # noqa: E402
import store  # noqa: E402
import team_shell  # noqa: E402
import team_windows  # noqa: E402
import toolkit  # noqa: E402
import updates  # noqa: E402
import win32  # noqa: E402
import words  # noqa: E402
from toolkit import Floating, Rect, Window  # noqa: E402

HERE = Path(__file__).resolve().parent
OWN = HERE / "ui"  # what the pages have only here: the fonts, the window's shadow
CSP = shared.CSP + "; font-src colleo:"


class Keys:
    """API keys in Windows' Credential Manager, read once at start."""

    def __init__(self, read=win32.read_key):
        self.keys = {name: key for name in models.KEYS if (key := read(name))}
        self.problem = ""

    def save(self, name, key):
        """ "" or why it is kept only until the app ends."""
        if key:
            self.keys[name] = key  # used by this run even when Windows refuses it
        else:
            self.keys.pop(name, None)
        try:
            (win32.save_key(name, key) if key else win32.drop_key(name))
        except (OSError, AttributeError) as e:
            return getattr(e, "strerror", None) or str(e)
        return ""


class Port(shared.Port):
    def front_unseen(self):
        return False

    def typing(self):
        return self.ui.hud.active

    def copy(self, text):
        self.ui.shell.do("copy", text=text)

    def copy_picture(self, png):
        return bool(self.ui.shell.wait("copy_picture", png=base64.b64encode(png).decode()))


class Updates(updates.Updates):
    """The MSI of the release, put in place by Windows' own installer after this app has ended."""

    platform = "windows-x64"

    def root(self, does, path="", sha256="", _version=""):
        if does != "install":
            return "Install the version you had again from the releases page."
        try:
            with open(path, "rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
                    return "The download was changed on this computer. Nothing was installed."
            ready = self.folder / "Colleo.msi"  # `install` removes the download itself
            ready.unlink(missing_ok=True)
            shutil.copyfile(path, ready)
        except OSError as e:
            return f"Could not replace Colleo ({e.strerror}). Nothing was changed."
        self.port.then_install = (str(ready), sha256)
        return ""

    @property
    def back_to(self):
        return None  # Windows' installer goes back only by removing the new version first


class UpdatePort:
    """What updates.Updates needs from the windows."""

    then_install = None

    def __init__(self, ui):
        self.ui = ui
        self.words = lambda text: ui.say(text)
        self.open, self.soon = desktop.open_link, ui.later
        self.work = lambda fn, done: ui.app.port.work(fn, done)
        self.changed = ui.changed

    def busy(self):
        """Restarting waits while anything is under way."""
        a = self.ui.app
        working = a.orb in ("listening", "thinking", "working", "waiting")
        return bool(a.status == "connected" and a.current or a.prompt or a.wanted or working)

    def ask(self, title, text, buttons, safe):
        """The button's number, None when closed. `safe`: the one Return presses, for a question that opens by itself."""
        w, over = self.ui.say, self.ui.windows.get("settings")
        return self.ui.shell.wait(
            "ask", id=over and over.id, title=w(title), text=w(text), buttons=[w(b) for b in buttons], safe=safe or 0
        )

    def leave(self):
        """Quits; a small program of Windows' waits for that, installs, and opens the app again."""
        if self.then_install:
            path, sha256 = self.then_install
            app = os.environ.get("COLLEO_APP_EXE", "")
            shell = os.environ.get("COLLEO_SHELL_PID", "0")
            desktop.powershell(HERE / "install-update.ps1", shell, str(path), sha256, app)
        self.ui.finish()


class Ui(shared.Shared):
    no_team = "Colleagues are not available here."

    def __init__(self, shell, loop):
        self.shell, self.loop = shell, loop
        self.views, self.protected = {}, False
        self.started = self.queued = False
        self.client, self.mic = None, None
        self.windows, self.sent = {}, {}
        self.last_level = 0
        self.last_app = 0  # the window the user was in last
        self.last_pid = 0  # and the program it belongs to
        self.front_waits = None  # what goes on once it is known which app is in front, asked at the start
        self.working = False  # on a task in Drive
        self.titles, self.app_names = {}, {}  # pid -> its name
        self.board = ink.Board(self.drew)
        self.followed_cmds, self.following, self.board_timer = [], 0, None
        self.files, self.inbox = {}, None
        self.reported = False
        self.running_apps, self.mics = [], []
        self.all_displays, self.rich, self.versions, self.languages = [], True, {}, []
        self.args = []
        self.tray = None

    unseen = asking = 0  # an app that says nothing about itself is still named by its window

    # ---- start

    def heard_shell(self, m):
        """An event of shell/main.js."""
        does = getattr(self, "on_" + str(m.pop("e", "")), None)
        if does:
            does(**m)

    def on_hello(self, displays, moves, dark, versions, languages):
        self.all_displays, self.rich = [toolkit.Display(d) for d in displays], moves
        self.versions, self.languages = versions, languages
        self.begin()
        self.on_args(self.args, first=True)

    captured = False  # started with --show-in-captures

    @property
    def solid(self):
        """Started with --no-transparency: no window has a shadow or round corners of its own."""
        return "--no-transparency" in self.args

    def on_args(self, args, first=False):
        if "--show-in-captures" in args:
            # Until Colleo ends: for a screenshot of a problem, and for a desktop that is itself
            # a picture sent elsewhere (some remote desktops and virtual machines).
            self.captured = True
            self.push()
        if not self.started:
            return
        if "--stop" in args:
            self.app.act_stop()
        elif "--settings" in args:
            self.open_window("settings")
        elif "--quit" in args:
            return self.finish()
        elif not self.settings["onboarded"]:
            self.open_window("setup")
        elif "--background" not in args:
            self.app.do({"a": "open"})
        self.changed()

    def begin(self):
        self.started = True
        self.settings = store.Settings()
        self.keyring = Keys()
        self.set_words()
        self.version = shared.read_version()
        self.here = desktop.Desktop(os.environ.get("COLLEO_APP_EXE") or sys.executable)
        self.reserved = self.here.reserved()
        self.brain = computer.Brain()
        self.speaker = parts.Speaker(self.shell)
        self.speech_out = parts.Speech(self.shell)
        self.voice = parts.Voice(self.speaker, self.speech_out)
        self.speech = computer.SpeechModels(lambda name: self.later(self.speech_changed, name))
        self.browser = browser_plugin.Plugin(self.changed, self.later, parts.launcher)
        self.sandboxes = sandboxes.Sandboxes(self.changed, self.later, parts.launcher)
        self.board.paused = not self.settings["drawingOn"]
        self.app = core.App(Port(self), self.settings, store.History(), store.Memory(), self.say)
        self.hud = Floating(self, "hud", "", shared.BAR, focusable=True)
        self.talk = Floating(self, "dialogue", "", shared.TALK, focusable=True)
        self.note = Floating(self, "draw", "note", shared.NOTE, through=True)
        self.preview = Floating(self, "draw", "preview", [n + 2 * preview.EDGE for n in preview.SMALL], focusable=True)
        self.pip = preview.Preview(self, self.preview)
        self.hands = Floating(self, "draw", "hands", shared.HANDS)
        area = self.primary().bounds
        self.canvas = Floating(self, "draw", "draw", (area.width, area.height))
        self.ripple = shared.Ripple(self)
        self.stage = browser_stage.BrowserStage(self)
        self.teamwork = team_shell.TeamShell(self)
        self.bars = []  # more of it, by Ctrl+N
        self.arrange()
        self.hud.fade(True)
        self.updates = Updates(parts.launcher, UpdatePort(self), self.version, store.data_dir() / "updates")
        self.tray = Tray()
        self.speech.refresh()
        self.start_client()
        self.every(300, self.watch_front)
        if self.settings["onboarded"]:
            # What the user agreed to before is asked again only when it changed.
            self.front_waits = []
            self.watch_front(lambda: self.app.do({"a": "begin"}))
        else:
            self.watch_front()

    # ---- the loop

    def every(self, ms, fn):
        return self.loop.every(ms, fn)

    def unschedule(self, n):
        self.loop.drop(n)

    def timer(self, seconds, fn):
        return toolkit.Timer(self.loop, seconds, fn)

    def later(self, fn, *args):
        self.loop.soon(fn, *args)

    def when_idle(self, fn):
        self.loop.when_idle(fn)

    open_link = staticmethod(desktop.open_link)

    def set_words(self):
        own = shared.UI.parent / "lang"  # the package's copy: the brain's wheel has none
        folder = own if own.is_dir() else shared.UI.parents[3] / "src/colleo/lang"
        have = {p.stem for p in folder.glob("*.json")}
        code = words.pick(self.settings["language"], self.languages or words.system_languages(), have)
        self.say = words.Words(code, (folder, shared.UI / "lang", HERE / "lang"))

    def system_facts(self):
        v = self.versions
        return [
            ("Desktop", f"Windows {v.get('electron', '')}, {len(self.all_displays)} display(s), stop key Esc twice"),
            ("Chromium", f"{v.get('chrome', '')}, language {self.say.code}"),
        ]

    # ---- displays: the windows' units, and the client's real pixels

    def on_displays(self, displays):
        self.all_displays = [toolkit.Display(d) for d in displays]
        if self.started:
            for view in self.windows.values():
                if view.full and view.fills is None:
                    view.set_card(*self.display_of(view.card.x + 20, view.card.y + 20).work)
            self.arrange()

    def on_theme(self, dark, moves):
        self.rich, self.tray_state = moves, None
        self.changed()

    def moves(self):
        return self.rich

    def primary(self):
        return next((d for d in self.all_displays if d.primary), self.all_displays[0])

    def displays(self):
        return [d.bounds for d in self.all_displays]

    def everywhere(self):
        """All displays together: drawings can be on any of them."""
        all_ = self.displays()
        x, y = min(r.x for r in all_), min(r.y for r in all_)
        return Rect(x, y, max(r.x + r.width for r in all_) - x, max(r.y + r.height for r in all_) - y)

    def display_of(self, x, y):
        return self.all_displays[toolkit.nearest(self.displays(), x, y)]

    def area_at(self, x, y):
        """The free part of the display that has this point."""
        return self.display_of(x, y).work

    def display_at(self, x, y):
        """The display at that place of the screen, or the nearest, in the client's units."""
        px = [d.px for d in self.all_displays]
        return list(px[toolkit.nearest(px, x, y)])

    def to_ui(self, x, y):
        d = self.all_displays[toolkit.nearest([d.px for d in self.all_displays], x, y)]
        return d.bounds.x + (x - d.px.x) / d.scale, d.bounds.y + (y - d.px.y) / d.scale

    def to_px(self, rect):
        x, y, w, h = rect
        d = self.display_of(x + w / 2, y + h / 2)
        return [d.px.x + (x - d.bounds.x) * d.scale, d.px.y + (y - d.bounds.y) * d.scale, w * d.scale, h * d.scale]

    # ---- windows

    def float(self, page, part, size, types=False, through=False):
        return Floating(self, page, part, size, focusable=types, through=through)

    def window(self, *args):
        view = Window(self, *args)
        if args[0] == "chat" and "dashboard" in self.windows:
            self.beside(view, self.windows["dashboard"])
        return view

    def fill_screen(self, page, part, name, monitor):
        size = (monitor.bounds.width, monitor.bounds.height)
        view = Window(self, part, "Colleo", size, page, fills=monitor)
        view.part = name
        return view

    def beside(self, view, other):
        """The chat next to the dashboard: right of it, else left, else over its right edge (AppWindows.place)."""
        f, a, w = other.card, self.area_at(other.card.x, other.card.y), view.card.width
        x = f.x + f.width + 12
        if x + w > a.x + a.width:
            x = f.x - w - 12 if f.x - w - 12 >= a.x else a.x + a.width - w
        view.set_card(x, f.y, w, view.card.height)

    def over(self):
        """Colleo's bar stays in front of its larger windows, which a click brings forward."""
        for view in (self.hud, self.talk, self.hands, *self.bars, *self.teamwork.floating.values()):
            if view.shown:
                self.shell.do("raise", id=view.id)

    def moved(self):
        """One of our windows is somewhere else, or came or went."""
        if self.started and not self.telling:
            self.telling = True
            self.when_idle(self.tell_soon)

    telling = False

    def tell_soon(self):
        self.telling = False
        self.tell_windows()

    def on_focus(self, id, on):  # noqa: A002 - the shell's own names
        view = self.views.get(id)
        if not view or view.active == on:
            return
        view.active = on
        if isinstance(view, Window):
            view.tell_frame()
        if view is self.hud and not on:
            self.timer(0.12, self.left_bar)
        self.tell_windows()
        self.changed()

    def on_minimized(self, id, on):  # noqa: A002
        if view := self.views.get(id):
            view.folded = on
            self.moved()

    def on_close(self, id):  # noqa: A002
        view = self.views.get(id)
        if isinstance(view, Window):
            view.closed()

    def on_sized(self, id, x, y, width, height):  # noqa: A002
        """The phone app's window, which has Windows' own frame."""
        view = self.views.get(id)
        if isinstance(view, Window) and not view.framed:
            view.card = view.outer = Rect(x, y, width, height)
            view.tell_rects()
            self.moved()

    def on_reloaded(self, id):  # noqa: A002
        if view := self.views.get(id):
            view.page.ready = False

    # ---- files for the pages

    def on_fetch(self, n, url, range):  # noqa: A002
        from urllib.parse import unquote

        host, _, path = url.removeprefix("colleo://").partition("/")
        path = (
            unquote(path.partition("?")[0].partition("#")[0])
            if host == "ui"
            else path.partition("?")[0].partition("#")[0]
        )
        m = shared.re.fullmatch(r"pdf/(\d+)/(.+)", path)
        if host == "app" and m and self.teamwork.allowed(file := unquote(m[2])):
            # Drawing a page takes a moment: not here.
            return self.app.port.work(
                lambda: self.teamwork.pdf_page(file, int(m[1])),
                lambda png: self.answer(n, png or None, "image/png", range),
            )
        return self.answer(n, *self.resource(host, path), range)

    def answer(self, n, data, kind, spread=""):
        if data is None:
            return self.shell.do("fetched", n=n, status=404, headers={}, body=None)
        headers = {"content-type": kind, "content-security-policy": CSP, "accept-ranges": "bytes", "cache-control": "no-store"}  # fmt: skip
        status, size = 200, len(data)
        part = shared.re.fullmatch(r"bytes=(\d+)-(\d*)", spread)
        if part and int(part[1]) < size:  # video asks for parts
            start, end = int(part[1]), min(int(part[2] or size - 1), size - 1)
            data, status = data[start : end + 1], 206
            headers["content-range"] = f"bytes {start}-{end}/{size}"
        return self.shell.do("fetched", n=n, status=status, headers=headers, body=base64.b64encode(data).decode())

    def resource(self, host, path):
        if host == "ui" and path.startswith("own/"):
            file = (OWN / path.removeprefix("own/")).resolve()
            if OWN in file.parents and file.is_file():
                kind = {".css": "text/css", ".js": "text/javascript", ".woff2": "font/woff2", ".ttf": "font/ttf"}
                return file.read_bytes(), kind.get(file.suffix, "text/plain")
            return None, ""
        data, kind = super().resource(host, path)
        if host == "ui" and kind == "text/html":
            data = data.replace(b"</head>", b'<link rel="stylesheet" href="colleo://ui/own/windows.css"></head>')
            data = data.replace(b"</body>", b'<script src="colleo://ui/own/windows.js"></script></body>')
        return data, kind

    # ---- what the pages say

    def on_said(self, id, value):  # noqa: A002
        view = self.views.get(id)
        if view is None:
            return
        if isinstance(view, Window) and view.page_is_app:
            return self.team_heard(view, Said(value))
        self.heard(view, Said(value))

    def on_link(self, url):
        desktop.open_link(url)

    def ui_frame(self, view, does):
        if isinstance(view, Window) and view.framed:
            view.frame(does)

    def ui_drag(self, view, click=None):
        self.shell.do("held", id=view.id, on=True)
        super().ui_drag(view, click)

        def over():
            if self.button_down():
                return True
            self.shell.do("held", id=view.id, on=False)
            return False

        self.every(30, over)

    def ui_fit(self, view, h):
        """A window as tall as what it says."""
        if isinstance(view, Window):
            view.fit(h)

    def ui_permission(self, _view, id):  # noqa: A002
        if id == "microphone":
            self.here.open_settings("privacy-microphone" if not self.here.microphone_allowed() else "sound")
        self.look_around()

    # ---- menus

    def menu(self, view, rows, at=None):
        """`rows`: (words, what it does, more) or None for a line. Keys go to the menu, also when it opens from
        a window that never has them."""
        lent = isinstance(view, Floating) and not view.takes_keys
        if lent:
            view.take_keyboard()
        does, out = [], []
        for r in rows:
            out.append(self.menu_row(r, does))

        def picked(n):
            if lent:
                view.leave_keyboard()
                self.focus_back()
            if n is not None:
                does[n]()

        self.shell.ask("menu", picked, id=view.id, rows=out, at=at)

    def menu_row(self, r, does):
        if r is None:
            return None
        name, fn, *more = r
        row = {"label": name, **(more[0] if more else {})}
        if isinstance(fn, list):
            row["items"] = [self.menu_row(x, does) for x in fn]
        else:
            row["n"] = len(does)
            does.append(fn or (lambda: None))
        return row

    def ui_menu(self, view):
        self.menu(view, self.menu_rows())

    def ui_step_menu(self, view, id, first, last):  # noqa: A002
        """The menu of a step that waits: PlanViews.swift's contextMenu."""
        rows = (("Move up", -1, not first), ("Move down", 1, not last), ("Remove", 0, True))
        self.menu(
            view,
            [
                (self.say(name), lambda does=does: view.page.call("stepMenu", id, does), {"on": on})
                for name, does, on in rows
            ],
        )

    def ui_choose(self, view, rows, at):
        """A list to choose from as the system's own menu; the page hears the number of what was picked."""

        def fill(rows):
            out = []
            for r in rows:
                if r.get("line"):
                    out.append(None)
                elif "head" in r:
                    out.append((r["head"], None, {"on": False}))
                elif "items" in r:
                    out.append((r["title"], fill(r["items"])))
                else:
                    checked = {"checked": True} if r["on"] else {}
                    out.append((r["title"], lambda n=r["n"]: view.page.call("chosen", n), checked))
            return out

        self.menu(view, fill(rows), [at[0], at[1] + at[3]])

    def ui_draw_menu(self, view, id):  # noqa: A002
        """DrawOverlay.swift's menu of a drawing."""
        window = next((i["window"] for i in self.board.items if i["id"] == id), None)
        rows = [("Erase this drawing", lambda: self.board.drop(id))]
        if window:
            rows.append(("Erase drawings in this window", lambda: self.board.drop_window(window)))
        rows.append(("Erase all drawings", self.board.clear))
        self.menu(view, [(self.say(name), lambda does=does: (does(), self.push_board())) for name, does in rows])

    # ---- what the pages show

    def push(self):
        super().push()
        # The screen is shared from the moment there is a session: a picture of it shows what is behind Colleo.
        protect = self.started and self.app.status == "connected" and not (self.settings["seeColleo"] or self.captured)
        if protect != self.protected:
            self.protected = protect
            self.shell.do("protect", on=protect)
        return False

    # ---- the client and the brain

    def stop_keys(self):
        return None  # Esc twice, always

    def start_client(self):
        try:
            client = computer.Client(
                self.brain, self.shortcuts(),
                lambda e: self.later(self.from_client, client, e), lambda err: self.later(self.client_gone, client, err[0]),
                parts.launcher,
            )  # fmt: skip
        except OSError as e:
            return self.app.show_problem(f"Colleo's client does not start: {e.strerror}")
        self.client = client
        return None

    # ---- sound

    def on_sound(self, what):
        kind = what.get("e")
        if kind in ("pcm", "mic_failed"):
            if self.shell.mic:
                self.shell.mic.take(what)
        elif kind == "mics":
            self.mics = what["mics"]
            if self.started:
                self.changed()
        elif kind == "voices":
            if self.started:
                self.speech_out.voices = [tuple(v) for v in what["voices"]]
        elif kind == "spoken" and self.started:
            self.speech_out.over(what["id"])

    # ---- the app the user is in

    @staticmethod
    def own_pid():
        return int(os.environ.get("COLLEO_SHELL_PID") or 0)

    def places(self):
        return win32.windows(self.own_pid())

    def pointer(self):
        return self.to_ui(*win32.pointer())

    def pressed_at(self, _view):
        return self.pointer()

    button_down = staticmethod(win32.button_down)

    def watch_front(self, then=None):
        """The app the user is in, or was in before one of our windows, the desktop or the taskbar."""
        window = win32.front()
        own = win32.pid_of(window) == self.own_pid()
        if window and window != self.last_app and not own and win32.class_of(window) not in win32.SHELL_CLASSES:
            self.last_app = window
            self.name_apps(then)
        elif then:
            self.name_apps(then)
        return self.started

    def name_apps(self, then=None):
        """Which apps run, and which is in front. On a thread: it starts a program."""
        asked = self.last_app

        def known(apps):
            self.app_names = self.titles = {a["pid"]: a["name"] for a in apps}
            pid = next((a["pid"] for a in apps if a.get("active")), None)
            if pid is None and win32.front() == asked:
                pid = 0  # one that cannot be shared, such as Windows Terminal
            if pid is not None and pid != self.last_pid:
                self.last_pid = pid
                self.changed()
            waiting, self.front_waits = self.front_waits or [], None
            for go in (then, *waiting):
                if go:
                    go()

        def look():
            apps = []
            try:
                apps = computer.apps()
            finally:
                self.later(known, apps)

        threading.Thread(target=look, daemon=True).start()

    def front_app(self):
        """(name, pid), or None."""
        name = self.app_names.get(self.last_pid)
        return (name, self.last_pid) if name else None

    def bring_forward(self, pid):
        """The window of that program, in front of the others and with the keyboard."""
        window = next((w for w, _ in self.places() if win32.pid_of(w) == pid), 0)
        if not window and win32.pid_of(self.last_app) == pid:
            window = self.last_app  # minimized
        win32.bring_forward(window)

    def focus_back(self):
        """The keyboard returns to the app the user was in."""
        mine = [v for v in self.floats() if v.active]
        for view in (self.hud, self.talk, *mine):
            view.leave_keyboard()
        if mine and self.last_app:
            win32.bring_forward(self.last_app)

    def tell_windows(self):
        """Where our own windows are, so the client never takes a click on them for one of the user's in an app."""
        if not self.started or not self.client:
            return
        seen = [v for v in self.floats() if not v.through]
        seen += [*self.windows.values(), *(v for _, v in self.teamwork.filled.values())]
        rects = [r for v in seen for r in v.screen_rects()]
        focused = any(v.active for v in self.views.values())
        told = (rects, focused, self.teamwork.reserved())
        if told == self.told:
            return
        ops = [{"op": "windows", "rects": rects, "focused": focused, "hide": []}]
        if not self.told or self.told[2] != told[2]:
            ops.append({"op": "screens", "reserved": told[2]})
        self.told = told
        for op in ops:
            self.send(op)
            self.teamwork.tell(op)

    # ---- the tray and notifications

    def set_tray(self, v):
        busy = v["orb"] in ("listening", "thinking", "working", "waiting")
        rows, tip = self.menu_rows(), self.tray_words(v["orb"])
        look = "light" if desktop.light_taskbar() else "dark"
        icon = "working" if busy else f"{'asks' if self.settings['confirmRisky'] else 'auto'}-{look}"
        self.tray_rows = rows
        now = ([r and r[0] for r in rows], tip, icon)
        if now != self.tray_state:
            self.tray_state = now
            self.shell.do("tray", icon=icon, tip=tip, rows=now[0])

    tray_rows = ()

    def on_tray(self, n):
        if n == "open":
            return self.on_args([])
        if isinstance(n, int) and n < len(self.tray_rows) and self.tray_rows[n]:
            self.tray_rows[n][1]()
        return None

    def notify(self, title, text):
        self.shell.do("notify", title=title, text=text)

    def on_answer(self, n, value=None):
        self.shell.answered(n, value)

    # ---- the end

    def on_quit(self):
        self.finish()

    def finish(self):
        if self.started:
            super().finish()

    def quit(self):
        self.shell.do("quit")
        self.loop.quit()


class Tray:
    """It is always there; the shell draws it."""

    def get_property(self, _name):
        return True


class Said:
    """What a page said, as the shared code reads it."""

    def __init__(self, value):
        self.value = value

    def to_string(self):
        return self.value if isinstance(self.value, str) else ""

    def to_json(self, _indent):
        return json.dumps(self.value)


def check():
    """The package's own test: every part is there and every page can be put together. No window, nothing sent."""
    ui = Ui(None, None)
    said = [ui.resource("ui", f"{page}.html")[0] for page in shared.PAGES]
    files = {f for text in said for f in shared.re.findall(rb'(?:src|href)="colleo://ui/([^"]+)"', text)}
    missing = [f.decode() for f in files if ui.resource("ui", f.decode())[0] is None]
    ui.settings = store.Settings(Path(os.devnull))
    ui.set_words()
    print(f"colleo {shared.read_version()}: {len(said)} pages, {len(files)} files, missing: {missing or 'none'}")
    return 1 if missing else 0


def main(argv):
    if "--check" in argv:
        return check()
    win32.real_pixels()
    # What goes to the shell is JSON alone; anything else that prints goes to the log.
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    loop = toolkit.Loop()
    shell = toolkit.Shell(loop, out)
    ui = Ui(shell, loop)
    ui.args = argv

    def gone():
        """The shell ended: nothing of Colleo stays behind."""
        if ui.started:
            ui.finish()
        loop.quit()

    shell.listen(ui.heard_shell, gone)
    loop.run()
    return 0


assert team_windows.VIEWS  # imported for its side: `shared` names the same module
if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
