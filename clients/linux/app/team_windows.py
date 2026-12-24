"""The team on the screen (TeamWindows.swift): the island, bubbles, the
walkie-talkie, the frame around a borrowed screen, a live preview for each
app a colleague works in, and the screens set aside for the team."""

import ctypes
import os
import re
import subprocess
from pathlib import Path

import computer
import preview
import screens
import voices

try:
    from gi.repository import Gdk, Gio, GLib, Gtk
except ImportError:
    pass  # Windows: its own app overrides what touches GTK (clients/windows/app/team_shell.py)

VIEWS = {
    "dashboard": ("Your team", (1240, 780), (980, 600)),
    "chat": ("Team chat", (380, 640), (320, 380)),
    "meeting": ("Meeting", (980, 600), (820, 500)),
}
ISLAND = (580, 330)
BUBBLES = (420, 620)
WALKIE = (712, 170)
PICTURES = ("image/png", "image/jpeg", "image/gif", "image/webp", "image/heic", "video/mp4", "video/quicktime", "application/pdf")  # fmt: skip
SOUNDS = {"finished": "complete", "asks": "message-new-instant"}


class ScreenSaverInfo(ctypes.Structure):
    """XScreenSaverInfo; one class for every call, as ctypes takes no other of the same shape."""

    _fields_ = [("window", ctypes.c_ulong), ("state", ctypes.c_int), ("kind", ctypes.c_int),
                ("since", ctypes.c_ulong), ("idle", ctypes.c_ulong), ("mask", ctypes.c_ulong)]  # fmt: skip


class Desk:
    """The session of one app a colleague works in, and its picture."""

    def __init__(self, client):
        self.client = client
        self.asked = {"op": "preview", "on": False, "large": False}
        self.pip = None
        self.expanded = False
        self.ratio = None
        self.slot = None


class TeamWindows:
    def __init__(self, ui):
        self.ui = ui
        self.desks = {}
        self.floating = {}
        self.frames = []
        self.filled = {}  # a display's key -> (role, window)
        self.watching = {}  # a view -> (whose pictures it shows, large)
        self.pages = {}  # a PDF's pages as pictures
        self.hearing = voices.Hearing()
        self.voices = voices.ColleagueVoices(lambda *said: ui.later(ui.app.on_speaking, *said))
        self.idle_way = None

    def pages_open(self, floating=False):
        """Every page of the team's own that is not an ordinary window."""
        out = [
            *self.floating.values(),
            *self.ui.stage.floats(),
            *self.frames,
            *(d.pip for d in self.desks.values() if d.pip),
        ]
        return out if floating else out + [v for role, v in self.filled.values() if role != "control"]

    # ---- the displays

    def displays(self):
        display = Gdk.Display.get_default()
        out, seen = [], {}
        for i in range(display.get_n_monitors()):
            m = display.get_monitor(i)
            name = " ".join(x for x in (m.get_manufacturer(), m.get_model()) if x) or f"{i + 1}"
            seen[name] = seen.get(name, 0) + 1
            key = name if seen[name] == 1 else f"{name} {seen[name]}"
            g = m.get_geometry()
            primary = m.is_primary() or (display.get_primary_monitor() is None and i == 0)
            out.append({"key": key, "name": m.get_model() or name, "primary": primary, "w": g.width, "h": g.height, "x": g.x, "y": g.y, "monitor": m})  # fmt: skip
        return out

    @staticmethod
    def monitor_at(x, y):
        return Gdk.Display.get_default().get_monitor_at_point(int(x), int(y))

    def plan(self):
        all_ = self.displays()
        roles, shared, reserved = screens.plan(all_, self.ui.settings["screenRoles"])
        return all_, roles, shared, reserved

    def shared(self):
        """The display where notes, the island, previews and agents' windows go."""
        all_, _, key, _ = self.plan()
        return next(d["monitor"] for d in all_ if d["key"] == key)

    def reserved(self):
        """The displays agents leave alone, as the client counts."""
        all_, _, _, keys = self.plan()
        k = self.ui.scale
        return [[d[n] * k for n in ("x", "y", "w", "h")] for d in all_ if d["key"] in keys]

    def screen_list(self):
        """For the settings: what each display is for."""
        all_, roles, _, _ = self.plan()
        chosen = self.ui.settings["screenRoles"]
        return [
            {k: d[k] for k in ("key", "name", "primary", "w", "h", "x", "y")}
            | {"role": chosen.get(d["key"]) or ("control" if screens.is_pad(d["name"]) else "none"), "now": roles.get(d["key"], "none")}
            for d in all_
        ]  # fmt: skip

    def unshared(self):
        """The display agents work on although the user set it aside: none is free."""
        all_, _, key, _ = self.plan()
        d = next(d for d in all_ if d["key"] == key)
        chosen = self.ui.settings["screenRoles"].get(key) or ("control" if screens.is_pad(d["name"]) else "none")
        return d["name"] if len(all_) > 1 and chosen != "none" else ""

    def set_role(self, key, role):
        s = self.ui.settings
        self.ui.app.change("screenRoles", screens.choose(self.displays(), s["screenRoles"], key, role))
        self.ui.arrange()

    # ---- what is on the screen

    def state(self):
        ui, app = self.ui, self.ui.app
        run = app.run_state
        agent = None
        if ui.pip.agent:
            agent = {"pid": ui.pip.agent, "app": "Colleo", "paused": run["paused"], "handsOn": app.hands_on, "cursor": ui.agent_cursor}  # fmt: skip
        frame = None
        if run.get("takeover"):
            frame = {"who": (app.team or {}).get("screen"), "paused": run["paused"]}
        view = app.choosing_view()
        more = {k: view.get(k) for k in ("settingUp", "setupProblem")}
        return {**app.team_view(), **more, "agent": agent, "frame": frame, "wide": False, "browse": ui.stage.state()}

    def update(self):
        ui, app = self.ui, self.ui.app
        s = self.state()
        for name in VIEWS:
            if name in ui.windows:
                ui.give(ui.windows[name], s)
        chat = ui.windows.get("chat")
        app.chat_in_front = bool(chat and chat.window.is_active())
        area = self.shared().get_geometry()
        work = self.shared().get_workarea()
        self.place(
            "island", bool(s["island"] and s["followed"]), ISLAND, area.x + (area.width - ISLAND[0]) / 2, area.y, s
        )
        self.place("bubbles", bool(s["bubbles"]), BUBBLES, work.x, work.y + work.height - BUBBLES[1], s, types=True)
        if s["walkie"]:
            x, y = ui.pointer()
            here = self.monitor_at(x, y).get_workarea()
            self.place("walkie", True, WALKIE, here.x + (here.width - WALKIE[0]) / 2, here.y + 8, s)
        else:
            self.place("walkie", False, WALKIE, 0, 0, s)
        self.update_frames(s)
        self.update_previews(s)
        self.update_filled(s)
        ui.stage.update(s)
        self.film()

    def place(self, name, on, size, x, y, state, types=False):
        """A floating window, made the first time it is needed."""
        view = self.floating.get(name)
        if view is None:
            if not on:
                return
            view = self.floating[name] = self.ui.float("team", name, size, types, name == "walkie")
        if on:
            if (int(x), int(y)) != view.place:
                view.move(x, y)
            self.ui.give(view, state)
        elif types:
            view.leave_keyboard()
        view.show(on)

    def update_frames(self, s):
        """Who has the screen while Colleo or a colleague uses the real pointer."""
        all_, _, _, reserved = self.plan()
        wanted = [d for d in all_ if d["key"] not in reserved] if s["frame"] else []
        while len(self.frames) < len(wanted):
            d = wanted[len(self.frames)]
            self.frames.append(self.ui.float("team", "frame", (d["w"], d["h"]), through=True))
        for i, view in enumerate(self.frames):
            if i < len(wanted):
                view.resize(wanted[i]["w"], wanted[i]["h"])
                view.move(wanted[i]["x"], wanted[i]["y"])
                self.ui.give(view, s)
            view.show(i < len(wanted))

    def update_filled(self, s):
        """The displays set aside for a page of their own."""
        all_, roles, _, _ = self.plan()
        wanted = {
            d["key"]: (roles[d["key"]], d) for d in all_ if roles.get(d["key"]) in ("dashboard", "wall", "control")
        }
        for key, (role, view) in list(self.filled.items()):
            if wanted.get(key, (None,))[0] != role:
                del self.filled[key]
                self.watching.pop(view, None)
                self.ui.stage.gone(view)
                self.ui.window_closed(view.part)
                view.window.destroy()
        for key, (role, d) in wanted.items():
            if key not in self.filled:
                view = self.ui.fill_screen("team" if role != "control" else "app", role, "fill:" + key, d["monitor"])
                self.filled[key] = (role, view)
            if role != "control":
                self.ui.give(self.filled[key][1], {**s, "wide": role == "dashboard"})

    def focus_dashboard_screen(self):
        """The dashboard's own screen, brought forward; False when there is none."""
        view = next((v for role, v in self.filled.values() if role == "dashboard"), None)
        if view:
            view.present()
        return bool(view)

    # ---- the apps colleagues work in

    def tell(self, op):
        """Where our own windows are and which displays to leave alone, for their sessions too."""
        for desk in self.desks.values():
            desk.client.send(op)

    def desk(self, d):
        """A colleague works in one app beside the others: a Background session of its own."""
        ui, who = self.ui, d["who"]
        old = self.desks.pop(who, None)
        if old:
            self.drop(who, old)
        if not d["open"] or ui.app.status != "connected":
            return

        def heard(e):
            kind = e["event"]
            if kind == "consent":  # the same brain and people the user agreed to a moment ago
                client.send({"op": "consent", "ok": ui.app.ready.get("recipients") == e["recipients"]})
            elif kind == "user" and e["what"] == "stop":
                ui.later(ui.app.act_stop)
            elif kind == "closed":
                client.close()
            ui.later(self.heard, who, client, e)

        client = computer.Client(ui.brain, [], heard, lambda _: ui.later(self.gone, who, client))
        self.desks[who] = Desk(client)
        client.send({
            "op": "hello", "brain": ui.brain.url, "mode": "background", "private": d["app"], "colleague": who,
            "confirmations": ui.settings["confirmRisky"], "stop_key": bool(ui.here.stop_key), "capabilities": [],
        })  # fmt: skip

    def heard(self, who, client, e):
        desk = self.desks.get(who)
        if desk is None or desk.client is not client:
            return
        if e["event"] == "peek":
            w = e["window"]
            desk.ratio = w[3] / max(1, w[2])
            return self.show_picture(who, e)
        if e["event"] == "ready":
            self.ui.told = None  # it knows nothing about our windows
            self.ui.tell_windows()
        self.ui.app.desk_event(who, e)

    def gone(self, who, client):
        desk = self.desks.get(who)
        if desk and desk.client is client:
            del self.desks[who]
            self.drop(who, desk)
            self.ui.app.desk_event(who, {"event": "closed"})

    def drop(self, who, desk):
        desk.client.close()
        if desk.pip:
            desk.pip.window.destroy()
        for view in self.viewers():
            view.page.call("picture", {"who": who, "gone": True})

    def viewers(self):
        """The pages that show pictures of work."""
        filled = [v for role, v in self.filled.values() if role != "control"]
        return [self.ui.windows["dashboard"], *filled] if "dashboard" in self.ui.windows else filled

    def show_picture(self, who, e):
        e = {**e, "who": who}
        desk = self.desks.get(who)
        for view in self.viewers():
            if who in self.watching.get(view, ((), False))[0]:
                view.page.call("picture", e)
        if desk and desk.pip and desk.pip.shown:
            desk.pip.page.call("picture", e)

    def films(self, who):
        """(whether a page shows this one, whether it shows it large)."""
        there = [large for view, (all_, large) in self.watching.items() if who in all_]
        return bool(there), any(there)

    def film(self):
        """Pictures are taken only while something shows them."""
        for who, desk in self.desks.items():
            d = self.ui.app.desks.get(who)
            on, large = self.films(who)
            small = bool(desk.pip and desk.pip.shown)
            ask = {"op": "preview", "on": bool(d and d["pid"] and (on or small)), "large": large or desk.expanded}
            if ask != desk.asked and d and d["pid"]:
                desk.asked = ask
                desk.client.send(ask)

    def update_previews(self, s):
        """One live preview per colleague in an app; on the wall when there is one."""
        ui = self.ui
        wall = any(role == "wall" for role, _ in self.filled.values())
        on = [who for who, d in s["desks"].items() if d["pid"] and not d["hidden"]] if ui.settings["showPreview"] and not wall else []  # fmt: skip
        for who, desk in self.desks.items():
            if who not in on:
                if desk.pip:
                    desk.pip.leave_keyboard()
                    desk.pip.show(False)
                continue
            if desk.pip is None:
                size = [n + 2 * preview.EDGE for n in preview.SMALL]
                desk.pip = ui.float("draw", "preview", size, True)
                desk.pip.window.set_title(ui.say("{0} at work", ui.app.name_of(who)))
            slot = on.index(who) + bool(ui.pip.agent)  # the main preview keeps the corner
            if slot != desk.slot:
                desk.slot = slot
                self.lay(desk)
            d = s["desks"][who]
            ui.give(desk.pip, {
                "who": who, "app": ui.app.name_of(who), "in": d["app"], "paused": d["paused"], "handsOn": d["handsOn"],
                "state": "Your turn" if d["handsOn"] else "Paused" if d["paused"] else "Working", "expanded": desk.expanded,
                "intent": "", "cursor": d["cursor"],
            })  # fmt: skip
            desk.pip.show()

    def lay(self, desk):
        a, edge = self.shared().get_workarea(), preview.EDGE
        w, h = preview.size(desk.expanded, desk.ratio, a)
        small = preview.SMALL
        columns = max(1, (a.width - 18) // (small[0] + 14))
        if desk.expanded:
            x, y = a.x + (a.width - w) / 2, a.y + (a.height - h) / 2
        else:
            x = a.x + a.width - 18 - small[0] - desk.slot % columns * (small[0] + 14)
            y = a.y + a.height - 18 - small[1] - desk.slot // columns * (small[1] + 14)
        desk.pip.resize(w + 2 * edge, h + 2 * edge)
        desk.pip.move(x - edge, y - edge)

    def desk_of(self, view):
        return next((d for d in self.desks.values() if d.pip is view), None)

    def toggle(self, view):
        desk = self.desk_of(view)
        if desk:
            desk.expanded = not desk.expanded
            self.lay(desk)

    # ---- sound

    def hear(self, pcm, done):
        ui, model = self.ui, self.ui.app.speech_here
        language = (ui.settings["voiceLanguage"] or ui.say.code).split("-")[0]

        def heard(text):
            ui.later(done, text)

        try:
            self.hearing.hear(pcm, model, language, heard)
        except OSError:
            done("")

    def sound(self, name):
        file = Path(f"/usr/share/sounds/freedesktop/stereo/{SOUNDS[name]}.oga")
        try:
            subprocess.Popen(["paplay", "--volume=26000", str(file)], stderr=subprocess.DEVNULL)
        except OSError:
            pass  # no sound is no harm

    def stop(self):
        self.voices.stop()
        self.hearing.stop()
        for desk in self.desks.values():
            desk.client.close()

    # ---- since the user's last touch

    def idle(self):
        """Seconds: GNOME says it on Wayland too; the X server knows it elsewhere."""
        for way in [self.idle_way] if self.idle_way else [self.idle_gnome, self.idle_x11]:
            seconds = way()
            if seconds is not None:
                self.idle_way = way
                return seconds
        return 0

    def idle_gnome(self):
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            said = bus.call_sync(
                "org.gnome.Mutter.IdleMonitor", "/org/gnome/Mutter/IdleMonitor/Core", "org.gnome.Mutter.IdleMonitor",
                "GetIdletime", None, GLib.VariantType("(t)"), Gio.DBusCallFlags.NO_AUTO_START, 300, None,
            )  # fmt: skip
            return said.unpack()[0] / 1000
        except GLib.Error:
            return None

    def idle_x11(self):
        try:
            if self.x11 is None:
                x, xss = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXss.so.1")
                x.XOpenDisplay.restype = xss.XScreenSaverAllocInfo.restype = ctypes.c_void_p
                x.XDefaultRootWindow.restype = ctypes.c_ulong
                x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
                xss.XScreenSaverQueryInfo.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ScreenSaverInfo)]
                self.x11 = (x, xss, x.XOpenDisplay(None))
            x, xss, display = self.x11
            info = ScreenSaverInfo()
            if display and xss.XScreenSaverQueryInfo(display, x.XDefaultRootWindow(display), ctypes.byref(info)):
                return info.idle / 1000
        except OSError:
            pass
        return None

    x11 = None

    # ---- files

    def allowed(self, path):
        """Only a file the brain put on the shown board is read for the page."""
        board = (self.ui.app.team or {}).get("board") or []
        return bool(path) and any(path == p["file"] or any(path == s.get("image") for s in p["slides"]) for p in board)

    def pdf_page(self, path, n):
        """One page as a PNG. Slow: call it on a thread."""
        key = (path, os.path.getmtime(path), n)
        if key not in self.pages:
            while len(self.pages) >= 40:
                self.pages.pop(next(iter(self.pages)))
            argv = ["pdftoppm", "-png", "-singlefile", "-f", str(n + 1), "-l", str(n + 1), "-scale-to", "1600", path]
            self.pages[key] = subprocess.run(argv, capture_output=True, timeout=30).stdout
        return self.pages[key]

    @staticmethod
    def pdf_length(path):
        out = subprocess.run(["pdfinfo", path], capture_output=True, text=True, timeout=10).stdout
        found = re.search(r"^Pages:\s+(\d+)", out, re.MULTILINE)
        return int(found[1]) if found else 1

    def choose_folder(self, view):
        w = self.ui.say
        title = w("Choose the project's folder, or make a new one")
        dialog = Gtk.FileChooserNative.new(title, view.window, Gtk.FileChooserAction.SELECT_FOLDER, None, None)
        dialog.set_create_folders(True)
        path = dialog.get_filename() if dialog.run() == Gtk.ResponseType.ACCEPT else ""
        history = bool(path) and any((p / ".git").exists() for p in [Path(path), *Path(path).parents])
        view.page.call("picked_folder", path or "", history)

    def choose_file(self, view, project):
        w = self.ui.say
        dialog = Gtk.FileChooserNative.new(
            w("Put on the board"), view.window, Gtk.FileChooserAction.OPEN, w("Put on the board"), None
        )
        kinds = Gtk.FileFilter()
        for kind in PICTURES:
            kinds.add_mime_type(kind)
        dialog.set_filter(kinds)
        if dialog.run() == Gtk.ResponseType.ACCEPT:
            self.ui.app.team_command(
                "board.add", text="", file=dialog.get_filename(), **({"project": project} if project else {})
            )
            self.ui.app.act_team_page(tab="Board")

    def open_patch(self, path):
        """The changes of a finished project, in the user's text editor."""
        if any(path == (p.get("changes") or {}).get("patch") for p in self.ui.app.projects_on):
            subprocess.Popen(["xdg-open", path], stderr=subprocess.DEVNULL)


class TeamPages:
    """What the team's pages ask of the window layer: a part of `Ui`."""

    def ui_team_open(self, _view, name):
        if name in VIEWS:
            self.open_window(name)

    def ui_team_ask(self, _view, text):
        a = self.app
        a.team_problem = ""
        if a.status == "connected":
            a.do({"a": "ask", "text": text})
        else:
            a.act_team("say")  # says why, and connects

    def ui_watch(self, view, who, large):
        self.teamwork.watching[view] = (tuple(who), large)
        self.changed()

    # The helpers' pages (browser_stage.py)
    def ui_stage_look(self, view, who):
        self.stage.watch(view, who)

    def ui_stage_act(self, view, who, kind, **m):
        self.stage.used(view, who, kind, **m)

    def ui_stage_keys(self, view):
        if view is self.stage.large:
            view.take_keyboard()
            self.over()

    def ui_stage_present(self, _view, who):
        self.stage.present(who)
        self.changed()

    def ui_stage_done(self, _view, who):
        self.stage.done(who)
        self.changed()

    def ui_stage_hide(self, _view):
        self.stage.close_small()

    def ui_stage_close(self, _view):
        self.stage.close()
        self.changed()

    def ui_desk_size(self, view):
        self.teamwork.toggle(view)
        self.changed()

    def ui_present(self, _view, who, text):
        c = self.app.colleague(who) or {}
        seat = next((i for i, x in enumerate(self.app.colleagues) if x.get("id") == who), 0)
        self.app.port.colleague_voice(text, who, c.get("voice", ""), seat)

    def ui_hush(self, _view):
        self.app.port.colleagues_quiet()

    def ui_pick_folder(self, view):
        self.teamwork.choose_folder(view)

    def ui_pick_file(self, view, project=None):
        self.teamwork.choose_file(view, project)
        self.changed()

    def ui_open_patch(self, _view, path):
        self.teamwork.open_patch(path)

    def ui_pdf_pages(self, view, path):
        if self.teamwork.allowed(path):
            self.app.port.work(
                lambda: self.teamwork.pdf_length(path), lambda n: view.page.call("pdf_pages", path, n or 1)
            )

    def ui_focus(self, view):
        view.take_keyboard()

    def ui_unfocus(self, view):
        view.leave_keyboard()
        self.focus_back()

    def ui_screen_role(self, _view, key, role):
        self.teamwork.set_role(key, role)
