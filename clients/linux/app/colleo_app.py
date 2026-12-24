#!/usr/bin/python3 -I
"""Colleo for Ubuntu: the bar at the top of the screen, and everything around it.

The Mac app's interface on GTK. The windows are web views of the pages in
`ui/`, which hold no logic: they show what `core.App.view()` says and send back
what the user did. The Rust client (`colleo-linux app`) does the capture, the
input and the safety rules; the brain plans. Only GTK and WebKit from Ubuntu
itself are used, with the system's Python.
"""

import ctypes
import json
import mimetypes
import os
import platform
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # -I leaves the script's own folder out

# X11 calls work in every session: a Wayland desktop lets no window choose its
# place or stay above the others, and Ubuntu runs XWayland beside it.
os.environ["GDK_BACKEND"] = "x11"
os.environ.setdefault("COLLEO_WEBKIT", os.path.join(os.path.dirname(os.path.realpath(__file__)), "colleo-webkit"))

import gi  # noqa: E402

for name, version in (
    ("Gtk", "3.0"),
    ("Soup", "3.0"),
    ("Gdk", "3.0"),
    ("GdkX11", "3.0"),
    ("WebKit2", "4.1"),
    ("Secret", "1"),
    ("Atspi", "2.0"),
):
    gi.require_version(name, version)
import cairo  # noqa: E402
from gi.repository import Atspi, Gdk, GdkPixbuf, GdkX11, Gio, GLib, Gtk, Secret, Soup, WebKit2  # noqa: E402

import browser_plugin  # noqa: E402
import browser_stage  # noqa: E402
import sandboxes  # noqa: E402
import computer  # noqa: E402
import core  # noqa: E402
import desktop  # noqa: E402
import disclosure  # noqa: E402
import ink  # noqa: E402
import models  # noqa: E402
import plans  # noqa: E402
import preview  # noqa: E402
import report  # noqa: E402
import store  # noqa: E402
import team_windows  # noqa: E402
import updates  # noqa: E402
import voices  # noqa: E402
import words  # noqa: E402

# Shared graphics buffers give black windows with NVIDIA's driver. The way around them that WebKit
# before 2.52 has (Ubuntu 22.04) never clears a see-through page: every shadow grows into a black box.
os.environ.setdefault(
    "WEBKIT_DISABLE_DMABUF_RENDERER" if WebKit2.get_minor_version() >= 52 else "WEBKIT_DMABUF_RENDERER_FORCE_SHM", "1"
)

APP_ID = desktop.APP_ID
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


def idle(fn, *args):
    """Run on the main loop, from any thread."""

    def once():
        fn(*args)
        return False

    GLib.idle_add(once)


# How much closer Inter's letters stand than they are drawn, so that a text is as wide as with the Mac's SF Pro:
# measured on pictures of the Mac app, for each font size, for the regular weight. The heavier ones need WIDER more.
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


class Timer:
    def __init__(self, seconds, fn):
        self.source = GLib.timeout_add(max(1, int(seconds * 1000)), self.run)
        self.fn = fn

    def run(self):
        self.source = 0
        self.fn()
        return False

    def cancel(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0


class Keyring:
    """API keys in the login keyring, read once at start."""

    def __init__(self):
        self.schema = Secret.Schema.new(APP_ID, Secret.SchemaFlags.NONE, {"account": Secret.SchemaAttributeType.STRING})
        self.keys = {}
        self.problem = ""
        for name in models.KEYS:
            try:
                key = Secret.password_lookup_sync(self.schema, {"account": name}, None)
            except GLib.Error as e:
                self.problem = e.message
                break
            if key:
                self.keys[name] = key

    def save(self, name, key):
        """ "" or why it is kept only until the app ends."""
        if key:
            self.keys[name] = key  # used by this run even when the keyring refuses it
        else:
            self.keys.pop(name, None)
        try:
            if key:
                Secret.password_store_sync(
                    self.schema, {"account": name}, Secret.COLLECTION_DEFAULT, f"Colleo: {name}", key, None
                )
            else:
                Secret.password_clear_sync(self.schema, {"account": name}, None)
        except GLib.Error as e:
            return e.message
        return ""


class Page(WebKit2.WebView):
    """One of the pages, and the messages to and from it."""

    def __init__(self, ui, page, part, heard, clear=True):
        content = WebKit2.UserContentManager()
        super().__init__(web_context=ui.web, user_content_manager=content)
        content.register_script_message_handler("colleo")
        content.connect("script-message-received::colleo", lambda _c, r: heard(r.get_js_value()))
        settings = self.get_settings()
        settings.set_enable_developer_extras(bool(os.environ.get("COLLEO_UI_DEBUG")))
        settings.set_enable_write_console_messages_to_stdout(bool(os.environ.get("COLLEO_UI_DEBUG")))
        settings.set_enable_page_cache(False)
        self.ready = False
        self.waiting = []
        self.connect("decide-policy", self.decide)
        # A window that opens where XWayland last saw the pointer hears that it came in,
        # wherever it is by now: only a move says so.
        self.connect("enter-notify-event", lambda *_: desktop.wayland())
        self.connect("leave-notify-event", self.left)
        self.pressed = None  # the last click: a menu that opens without one may not get the pointer
        self.connect("button-press-event", lambda _w, e: setattr(self, "pressed", e.copy()) or False)
        self.connect("web-process-terminated", lambda *_: self.reload())
        if clear:
            self.set_background_color(Gdk.RGBA(0, 0, 0, 0))
        self.load_uri("colleo://app/" if page == "app" else f"colleo://ui/{page}.html#{part}")

    def decide(self, _view, decision, kind):
        """Only the app's own pages load here. A link the user clicks opens in their browser."""
        if kind == WebKit2.PolicyDecisionType.RESPONSE:
            return False
        action = decision.get_navigation_action()
        uri = action.get_request().get_uri()
        if uri.startswith("colleo://") and kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            return False
        if uri.startswith("https://") and action.is_user_gesture():
            open_link(uri)
        decision.ignore()
        return True

    def left(self, _w, e):
        """XWayland says the pointer left at the last place it had in the window, and the page
        would take it for still there: what opens under the pointer would stay open."""
        dragging = e.state & (
            Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK
        )
        if e.x < 0 or dragging or e.mode != Gdk.CrossingMode.NORMAL or e.detail == Gdk.NotifyType.INFERIOR:
            return False
        self.pointer_out()
        return True

    def pointer_out(self):
        e = Gdk.Event.new(Gdk.EventType.LEAVE_NOTIFY)
        e.window, e.send_event, e.time = self.get_window(), True, Gtk.get_current_event_time()
        e.x = e.y = e.x_root = e.y_root = -1
        e.mode, e.detail = Gdk.CrossingMode.NORMAL, Gdk.NotifyType.NONLINEAR
        e.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
        self.event(e)

    def let_go(self):
        """The desktop moves the window from here on, and the page never hears that the button came up."""
        e = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
        seat = Gdk.Display.get_default().get_default_seat()
        e.window, e.send_event, e.time = self.get_window(), True, Gtk.get_current_event_time()
        e.button, e.state = 1, Gdk.ModifierType.BUTTON1_MASK
        _, e.x, e.y, _ = e.window.get_device_position_double(seat.get_pointer())
        e.set_device(seat.get_pointer())
        self.event(e)

    def call(self, fn, *args):
        script = f"window.{fn}&&window.{fn}({','.join(json.dumps(a) for a in args)})"
        if self.ready:
            self.evaluate_javascript(script, -1, None, None, None, None)
        else:
            self.waiting.append(script)

    def loaded(self):
        self.ready = True
        waiting, self.waiting = self.waiting, []
        for script in waiting:
            self.evaluate_javascript(script, -1, None, None, None, None)


def open_link(uri):
    if uri and uri.startswith("https://"):
        subprocess.Popen(["xdg-open", uri], stderr=subprocess.DEVNULL)


# What a screen reader and the list of windows call them.
TITLES = {
    "note": "Colleo plan progress", "island": "Colleo project", "bubbles": "Messages from your team", "frame": "Screen in use",
    "browsing": "Colleo's browser", "browsed": "Colleo's browser",
}  # fmt: skip


class Floating:
    """A see-through window above the others that takes clicks only where the page has something."""

    def __init__(self, ui, page, part, size, focusable=False, through=False):
        self.ui, self.part = ui, part
        self.through = through  # only to look at: every click goes to what is behind it
        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL if focusable else Gtk.WindowType.POPUP)
        w = self.window
        w.set_title(ui.say(TITLES.get(part, "Colleo")))
        w.set_default_size(*size)
        w.set_size_request(*size)
        w.set_decorated(False)
        w.set_resizable(False)
        w.set_app_paintable(True)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        w.set_accept_focus(False)
        w.set_focus_on_map(False)
        w.set_keep_above(True)
        w.stick()
        visual = w.get_screen().get_rgba_visual()
        if visual:
            w.set_visual(visual)
        self.rects = []
        self.place = self.spot = (0, 0)  # where the page goes; where its window is
        self.shift = (0, 0)
        self.kept = focusable  # the desktop keeps such a window on one screen
        self.shown = False
        self.page = Page(ui, page, part, lambda v: ui.heard(self, v))
        self.under = False  # the pointer is over it
        self.page.connect("motion-notify-event", lambda *_: setattr(self, "under", True) or False)
        self.page.connect("leave-notify-event", lambda *_: setattr(self, "under", False) or False)
        w.add(self.page)
        w.connect("realize", lambda *_: self.shape())
        if ui.here.forgets_shapes:
            w.connect_after("draw", lambda *_: self.shape(drawing=True))
        w.connect("configure-event", self.moved)
        w.connect("delete-event", lambda *_: True)
        self.page.show()
        w.realize()

    def moved(self, _w, e):
        self.spot = (e.x, e.y)
        self.place = (e.x + self.shift[0], e.y + self.shift[1])
        self.ui.tell_windows()
        return False

    def move(self, x, y):
        self.place = self.spot = x, y = int(x), int(y)
        if self.kept:
            w, h = self.window.get_size_request()
            a = self.ui.area_at(x + w / 2, y + min(h, 400) / 2)
            self.spot = max(a.x, min(x, a.x + a.width - w)), max(a.y, min(y, a.y + a.height - h))
            shift = x - self.spot[0], y - self.spot[1]
            if shift != self.shift:
                self.shift = shift
                self.page.call("shift", *shift)
        self.window.move(*self.spot)

    def resize(self, w, h):
        self.window.set_size_request(w, h)
        self.window.resize(w, h)

    def show(self, on=True):
        if on == self.shown:
            return
        self.shown = on
        if on:
            self.window.show()
            self.window.move(*self.spot)
            self.shape()
        else:
            self.window.hide()
        self.ui.tell_windows()

    def fade(self, on, long=0.18):
        """`show`, but softly."""
        if on == self.wanted:
            return
        self.wanted, w = on, self.window
        if not self.ui.moves():
            return self.show(on)
        if on and not self.shown:
            w.set_opacity(0)
            self.show()
        first, since = w.get_opacity(), time.monotonic()

        def step():
            if self.wanted != on:
                return False
            part = min(1, (time.monotonic() - since) / long)
            w.set_opacity(first + (on - first) * ease(part, on))
            if part == 1 and not on:
                self.show(False)
                w.set_opacity(1)
            return part < 1

        GLib.timeout_add(16, step)

    wanted, dot = False, 0
    settling, settled = None, 0.0

    def settle(self):
        """One more picture, for the rare time when the last one came before its shape."""
        self.settling, self.settled = None, time.monotonic()
        self.window.queue_draw()
        return False

    def shape(self, drawing=False):
        """The rest of the window is not there: clicks go to what is behind it."""
        gdk = self.window.get_window()
        if not gdk:
            return
        region = cairo.Region()
        for x, y, w, h, _ in self.rects:
            region.union(cairo.RectangleInt(x, y, w, h))
        taken = cairo.Region() if self.through else region
        if self.ui.here.forgets_shapes:
            # GNOME 42 (Ubuntu 22.04) on Wayland forgets it with every new picture, and then the whole
            # window takes the clicks. It listens again when the shape changes just before the picture,
            # so a dot wanders: one left out in the corner, or outside the window, which counts where none is taken.
            self.dot = self.dot % 8 + 1
            if self.through or not self.rects:
                taken.union(cairo.RectangleInt(-1 - self.dot, -2, 1, 1))
            else:
                x, y = self.rects[0][:2]
                taken.subtract(cairo.RectangleInt(int(x) + self.dot, int(y), 1, 1))
            if not drawing:
                self.window.queue_draw()
            elif not self.settling and time.monotonic() > self.settled + 0.1:
                self.settling = GLib.timeout_add(150, self.settle)
        gdk.input_shape_combine_region(taken, 0, 0)
        if drawing:
            return
        if not self.window.get_screen().is_composited():
            # Without a compositor the see-through part would be black.
            solid = cairo.Region()
            for r in self.rects:
                for box in rounded(*r):
                    solid.union(cairo.RectangleInt(*box))
            gdk.shape_combine_region(solid, 0, 0)

    def pointer_went(self, x, y):
        """Colleo moved the pointer there: XWayland tells a window that it left only when a mouse moved it."""
        if self.under and not any(r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3] for r in self.screen_rects()):
            self.under = False
            self.page.pointer_out()

    def screen_rects(self):
        k = self.ui.scale
        x, y = self.spot
        return [[(x + r[0]) * k, (y + r[1]) * k, r[2] * k, r[3] * k] for r in self.rects] if self.shown else []

    def take_keyboard(self):
        """The user opened it or it asks them something."""
        w = self.window
        w.set_accept_focus(True)
        gdk = w.get_window()
        if gdk and self.shown:
            w.present_with_time(GdkX11.x11_get_server_time(gdk))
            self.page.grab_focus()

    def leave_keyboard(self):
        self.window.set_accept_focus(False)

    def give_keyboard_back(self):
        """Wayland lets no app choose the next window. When this one goes the desktop
        picks the one the user was in, and it comes back without the keyboard."""
        self.window.hide()
        self.window.show()
        self.window.move(*self.spot)
        self.shape()


def ease(t, on):
    """How far it is after the part `t` of the time: quick at first when it comes (.22 1 .36 1), even when it goes (.4 0 .6 1)."""
    x1, y1, x2, y2 = (0.22, 1, 0.36, 1) if on else (0.4, 0, 0.6, 1)
    low, high = 0.0, 1.0
    for _ in range(12):
        m = (low + high) / 2
        low, high = (m, high) if 3 * (1 - m) ** 2 * m * x1 + 3 * (1 - m) * m * m * x2 + m**3 < t else (low, m)
    m = (low + high) / 2 if 0 < t < 1 else t
    return 3 * (1 - m) ** 2 * m * y1 + 3 * (1 - m) * m * m * y2 + m**3


def rounded(x, y, w, h, r):
    """A rounded rectangle as rows of boxes."""
    r = min(r, w // 2, h // 2)
    for i in range(r):
        cut = r - int((r * r - (r - i - 0.5) ** 2) ** 0.5)
        yield x + cut, y + i, w - 2 * cut, 1
        yield x + cut, y + h - 1 - i, w - 2 * cut, 1
    yield x, y + r, w, h - 2 * r


class Ripple:
    """The small circle where Colleo acted (BuddyModel.swift, Flight.swift): it comes when the hand would be there."""

    SIZE = 52

    def __init__(self, ui):
        self.ui = ui
        self.view = Floating(ui, "draw", "ripple", (self.SIZE, self.SIZE), through=True)
        self.at = None
        self.timers = []

    def go(self, x, y):
        a = self.at or self.ui.pointer()
        self.at = x, y
        for timer in self.timers:
            GLib.source_remove(timer)
        far = ((a[0] - x) ** 2 + (a[1] - y) ** 2) ** 0.5
        self.timers = [GLib.timeout_add(int(1000 * min(1.2, max(0.55, far / 900))), self.land)]

    def land(self):
        x, y = self.at
        self.view.move(round(x - self.SIZE / 2), round(y - self.SIZE / 2))
        self.view.page.call("show", {})
        self.view.show()
        self.timers = [GLib.timeout_add(600, self.gone)]
        return False

    def gone(self):
        self.timers = []
        self.view.show(False)
        return False


TITLE_BAR = 40  # of the phone app's window, which the desktop puts on top of its size
# The page draws the title bar and round corners (AppWindows in main.swift); GTK draws the shadow and takes the edges.
SHADOW = b"""
.colleo-window, .colleo-window decoration { background: none; border: 0; border-radius: 16px; }
.colleo-window decoration { box-shadow: 0 0 0 1px alpha(black, .16), 0 16px 40px alpha(black, .36); margin: 10px; }
.colleo-window decoration:backdrop { box-shadow: 0 0 0 1px alpha(black, .12), 0 16px 40px transparent, 0 7px 20px alpha(black, .22); }
.colleo-window.maximized decoration, .colleo-window.fullscreen decoration, .colleo-window.tiled decoration { border-radius: 0; }
"""


class Window:
    """An ordinary window: settings, setup, history, the team."""

    def __init__(self, ui, part, title, size, page="windows", smallest=None, fills=None):
        self.ui, self.part = ui, part
        self.window = Gtk.Window(title=title, icon_name=APP_ID)
        self.framed = page != "app" and fills is None
        # As large as asked, or as fits: what is at the bottom must be in reach on a small or finely scaled display.
        room = Gdk.Display.get_default().get_monitor_at_point(*ui.pointer()).get_workarea()
        fits = (room.width - 16, room.height - (0 if self.framed else TITLE_BAR) - 8)
        w, h = map(min, size, fits)
        self.window.set_default_size(w, h)
        if smallest:
            self.window.set_size_request(*map(min, smallest, fits))
        if self.framed:  # GTK would count the shadow as part of the window, and put a tall one too low
            self.window.move(room.x + (room.width - w) // 2, room.y + (room.height - h) // 2)
        else:
            self.window.set_position(Gtk.WindowPosition.CENTER)
        self.window.set_wmclass(APP_ID, APP_ID)
        heard = ui.team_heard if page == "app" else ui.heard
        self.page = Page(ui, page, part, lambda v: heard(self, v), clear=self.framed)
        self.window.add(self.page)
        self.window.connect("delete-event", self.closed)
        self.window.connect("notify::is-active", lambda *_: (self.tell_frame(), ui.changed()))
        if self.framed:
            style = Gtk.CssProvider()
            style.load_from_data(SHADOW)
            self.window.get_style_context().add_class("colleo-window")
            Gtk.StyleContext.add_provider_for_screen(ui.screen, style, Gtk.STYLE_PROVIDER_PRIORITY_USER)
            if ui.screen.get_rgba_visual():
                self.window.set_visual(ui.screen.get_rgba_visual())
            bar = Gtk.Box(no_show_all=True)
            self.window.set_titlebar(bar)
            bar.hide()
            self.window.connect("window-state-event", lambda *_: idle(self.tell_frame))
            if smallest is None:  # as on the Mac, only the team's windows change size
                self.page.set_size_request(*map(min, size, fits))
                self.window.set_resizable(False)
        if fills is not None:  # a display set aside for this page: it fills it, and stays
            self.window.set_decorated(False)
            self.window.set_skip_taskbar_hint(True)
            self.window.stick()
            area = fills.get_geometry()
            self.window.move(area.x, area.y)
            self.window.fullscreen_on_monitor(ui.screen, ui.monitor_number(fills))
        self.window.show_all()
        if fills is None:
            self.present()

    def tell_frame(self):
        """The page's title bar follows the window: in front or not, and with no round corners when it fills the screen."""
        gdk = self.window.get_window()
        if not self.framed or not gdk:
            return
        full = Gdk.WindowState.MAXIMIZED | Gdk.WindowState.FULLSCREEN | Gdk.WindowState.TILED
        self.page.call("front", self.window.is_active())
        self.page.call("filled_", bool(gdk.get_state() & full) or not self.ui.screen.is_composited())

    def frame(self, does):
        """What a button or a drag on the page's title bar asks for."""
        w = self.window
        if does == "close":
            self.closed()
        elif does == "mini":
            w.iconify()
        elif does == "zoom" and w.get_resizable():
            (w.unmaximize if w.is_maximized() else w.maximize)()
        elif does == "move" and self.ui.button_down():
            _, x, y = Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
            now = GdkX11.x11_get_server_time(w.get_window())
            self.page.let_go()
            w.begin_move_drag(1, x, y, now)

    def present(self, tries=4):
        """To the front. GNOME may leave a window that has only just opened behind the
        others, and grants the same request a moment later."""
        self.window.present_with_time(GdkX11.x11_get_server_time(self.window.get_window()))

        def again():
            if self.window.get_window() and self.window.get_mapped() and not self.window.is_active():
                self.present(tries - 1)

        if tries > 1:
            GLib.timeout_add(150, again)

    def closed(self, *_):
        if self.part.startswith("fill:"):
            return True
        self.ui.window_closed(self.part)
        self.window.destroy()
        return True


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
        return Timer(seconds, fn)

    def changed(self):
        self.ui.changed()

    def asks_for_pointer(self):
        return desktop.wayland()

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

    def front_unseen(self):
        pid = self.ui.last_pid
        nameless = pid and os.path.exists(f"/proc/{pid}") and not self.ui.front_app()
        return self.ui.unseen or bool(nameless)

    def draw(self, e):
        self.ui.draw(e)

    def bring_forward(self, pid):
        self.ui.bring_forward(pid)

    def fly(self, x, y):
        k = self.ui.scale
        self.ui.agent_cursor = [x, y]
        self.ui.ripple.go(x / k, y / k)

    def notify(self, title, text, sound=False):
        self.ui.notify(title, text)
        if sound:
            self.ui.teamwork.sound("asks")

    def focus_back(self):
        self.ui.focus_back()

    def typing(self):
        active = self.ui.active_window()
        return bool(active and active.get_xid() == self.ui.hud.window.get_window().get_xid())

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
            idle(done, said)

        threading.Thread(target=run, daemon=True).start()

    def sign_in(self, cli, started, page, done):
        self.work(lambda: plans.sign_in(cli, lambda url: idle(page, url), lambda *how: idle(done, *how)), started)

    def folder(self):
        return store.data_dir()

    def come_forward(self):
        for name in ("setup", "settings"):
            if name in self.ui.windows:
                return self.ui.windows[name].present()

    def copy(self, text):
        board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        board.set_text(text, -1)
        board.store()

    def copy_picture(self, png):
        try:
            loader = GdkPixbuf.PixbufLoader()
            loader.write(png)
            loader.close()
        except GLib.Error:
            return False
        board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        board.set_image(loader.get_pixbuf())
        board.store()
        return True

    def setting(self, key, value):
        self.ui.setting(key, value)


class UpdatePort:
    """What updates.Updates needs from the windows."""

    def __init__(self, ui):
        self.ui = ui
        self.words = lambda text: ui.say(text)
        self.open, self.soon = open_link, idle
        self.work = lambda fn, done: ui.app.port.work(fn, done)
        self.changed = ui.changed

    def busy(self):
        """Restarting waits while anything is under way."""
        a = self.ui.app
        working = a.orb in ("listening", "thinking", "working", "waiting")
        return bool(a.status == "connected" and a.current or a.prompt or a.wanted or working)

    def ask(self, title, text, buttons, safe):
        """The button's number, None when closed. `safe`: the one Return presses, for a question that opens by itself."""
        w = self.ui.say
        box = Gtk.MessageDialog(
            transient_for=self.ui.windows["settings"].window if "settings" in self.ui.windows else None,
            modal=True, text=w(title), secondary_text=w(text), icon_name=APP_ID,
        )  # fmt: skip
        for i, b in reversed(list(enumerate(buttons))):
            box.add_button(w(b), i)
        box.set_default_response(safe or 0)
        box.get_widget_for_response(safe or 0).grab_focus()
        box.set_keep_above(True)
        box.present_with_time(Gtk.get_current_event_time())
        pick = box.run()
        box.destroy()
        return pick if pick >= 0 else None

    def leave(self):
        """Quits, and opens the app again once this process has ended."""
        wait = 'while kill -0 "$1" 2>/dev/null; do sleep 0.2; done; exec "$2"'
        command = os.environ.get("COLLEO_APP_COMMAND") or "/usr/bin/colleo-app"
        subprocess.Popen(["/bin/sh", "-c", wait, "sh", str(os.getpid()), command], start_new_session=True)
        self.ui.finish()


class Ui(team_windows.TeamPages, Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.started = False
        self.queued = False
        self.client = None
        self.ops = []
        self.windows = {}
        self.mic = None
        self.last_level = 0
        self.last_app = None  # the window the user was in last (X11)
        self.last_app_pid = 0
        self.last_pid = 0  # and the program it belongs to
        self.points = desktop.wayland()  # what `scale` is about
        self.working = False  # on a task in Drive
        self.unseen = False  # the one in front now is none that tells about itself
        self.fronts = 0  # how often one said it is in front
        self.front_waits = None  # what goes on once the desktop has said which app is in front, asked at the start
        self.asking = 0  # the desktop's own dialog in front, such as Share: the app is still the one from before
        self.titles = {}  # pid -> the name its launcher shows
        self.sent = {}
        self.board = ink.Board(self.drew)
        self.followed_cmds, self.following = [], 0
        self.board_timer = None
        self.files, self.inbox = {}, None
        self.reported = False
        self.running_apps = []
        self.app_names = {}  # pid to the name the client knows an app by
        self.mics = []

    # ---- start

    def do_command_line(self, line):
        args = line.get_arguments()[1:]
        first = not self.started
        if first:
            self.begin()
        if "--stop" in args:
            self.app.act_stop()
        elif "--settings" in args:
            self.open_window("settings")
        elif "--quit" in args:
            self.finish()
        elif not self.settings["onboarded"]:
            self.open_window("setup")
        elif "--background" not in args:
            self.app.do({"a": "open"})
        self.changed()
        return 0

    def do_activate(self):
        pass

    def begin(self):
        self.started = True
        self.hold()
        self.settings = store.Settings()
        self.keyring = Keyring()
        self.set_words()
        self.version = ink.brain_module("commands") and read_version()
        command = os.environ.get("COLLEO_APP_COMMAND") or "/usr/bin/colleo-app"
        self.here = desktop.Desktop(Gio, command)
        self.reserved = self.here.reserved()
        self.brain = computer.Brain()
        self.speaker = computer.Speaker()
        self.voice = computer.Voice(self.speaker)
        self.speech = computer.SpeechModels(lambda name: idle(self.speech_changed, name))
        self.browser = browser_plugin.Plugin(self.changed, idle)
        self.sandboxes = sandboxes.Sandboxes(self.changed, idle)
        self.follow_colors()
        self.web = WebKit2.WebContext.new_ephemeral()
        self.web.set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)
        self.web.register_uri_scheme("colleo", self.serve)
        self.web.get_security_manager().register_uri_scheme_as_secure("colleo")
        self.board.paused = not self.settings["drawingOn"]
        self.app = core.App(Port(self), self.settings, store.History(), store.Memory(), self.say)
        self.screen = Gdk.Screen.get_default()
        GLib.timeout_add(400, self.watch_front)  # GTK tells no one when the active window changes
        self.count_points()
        self.screen.connect("monitors-changed", lambda *_: (self.count_points(), self.arrange()))
        self.hud = Floating(self, "hud", "", BAR, focusable=True)
        self.talk = Floating(self, "dialogue", "", TALK, focusable=True)
        self.note = Floating(self, "draw", "note", NOTE, through=True)
        self.preview = Floating(self, "draw", "preview", [n + 2 * preview.EDGE for n in preview.SMALL], focusable=True)
        self.pip = preview.Preview(self, self.preview)
        self.hands = Floating(self, "draw", "hands", HANDS)
        area = (
            Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
        ).get_geometry()
        self.canvas = Floating(self, "draw", "draw", (area.width, area.height))
        self.ripple = Ripple(self)
        self.stage = browser_stage.BrowserStage(self)
        self.teamwork = team_windows.TeamWindows(self)
        self.arrange()
        self.bars = []  # more of it, by Ctrl+N
        self.hud.fade(True)
        self.hud.window.connect("focus-out-event", lambda *_: GLib.timeout_add(120, self.left_bar) and False)
        self.watch_front()
        if desktop.wayland():
            self.hear_front()
        self.updates = updates.Updates(computer.launcher, UpdatePort(self), self.version, store.data_dir() / "updates")
        self.make_tray()
        self.speech.refresh()
        self.start_client()
        begin = lambda: self.name_apps(lambda: self.app.do({"a": "begin"}))  # noqa: E731
        if not self.settings["onboarded"]:
            begin = lambda: None  # noqa: E731
        # What the user agreed to before is asked again only when it changed.
        if desktop.wayland():
            self.front_waits = []
            self.find_front(begin)
        else:
            begin()

    @property
    def scale(self):
        """How many of the client's units go into one of GTK's: pixels on X11, points on Wayland."""
        return 1 if self.points else self.hud.window.get_scale_factor()

    def count_points(self, *_):
        """GNOME lays its displays out in points, or in pixels where an older one has no scales between 100 and 200 %."""
        self.points = desktop.wayland()
        try:
            state = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
                "org.gnome.Mutter.DisplayConfig",
                "/org/gnome/Mutter/DisplayConfig",
                "org.gnome.Mutter.DisplayConfig",
                "GetCurrentState",
                None,
                None,
                Gio.DBusCallFlags.NO_AUTO_START,
                1000,
            )
            self.points = self.points and state.unpack()[3].get("layout-mode") != 2
        except GLib.Error:
            pass  # another desktop

    def monitor(self):
        """The display Colleo shares with the user."""
        return self.teamwork.shared().get_geometry()

    @staticmethod
    def displays():
        display = Gdk.Display.get_default()
        return [display.get_monitor(i).get_geometry() for i in range(display.get_n_monitors())]

    def everywhere(self):
        """All displays together: drawings can be on any of them."""
        first, *more = self.displays()
        for m in more:
            first = Gdk.rectangle_union(first, m)
        return first

    @staticmethod
    def moves():
        return Gtk.Settings.get_default().get_property("gtk-enable-animations")

    def display_at(self, x, y):
        """The display at that place of the screen, or the nearest."""
        m = Gdk.Display.get_default().get_monitor_at_point(int(x / self.scale), int(y / self.scale)).get_geometry()
        return [n * self.scale for n in (m.x, m.y, m.width, m.height)]

    @staticmethod
    def monitor_number(monitor):
        display = Gdk.Display.get_default()
        return next(i for i in range(display.get_n_monitors()) if display.get_monitor(i) == monitor)

    def float(self, page, part, size, types=False, through=False):
        return Floating(self, page, part, size, focusable=types, through=through)

    def over(self):
        """Colleo's bar stays in front of its larger windows, which a click brings forward."""

        def raise_():
            for view in (self.hud, self.talk, self.hands, *self.bars, *self.teamwork.floating.values()):
                gdk = view.window.get_window()
                if view.shown and gdk:
                    gdk.raise_()
            return False

        GLib.timeout_add(60, raise_)  # after the desktop has answered the click

    def fill_screen(self, page, part, name, monitor):
        view = Window(
            self, part, "Colleo", (monitor.get_geometry().width, monitor.get_geometry().height), page, fills=monitor
        )
        view.part = name
        return view

    @staticmethod
    def later(fn, *args):
        idle(fn, *args)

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

    def area_at(self, x, y):
        """The free part of the display that has this point."""
        display = Gdk.Display.get_default()
        for i in range(display.get_n_monitors()):
            m = display.get_monitor(i)
            g = m.get_geometry()
            if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                return m.get_workarea()
        return self.work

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
            GLib.source_remove(self.leaving)
            self.leaving = 0
        if on:
            self.talk.fade(True, 0.2)
        elif self.talk.wanted and self.app.companion == "done" and self.app.reset:

            def go():
                self.leaving = 0
                self.talk.fade(False)
                return False

            self.leaving = GLib.timeout_add(2200, go)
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

    # ---- files for the pages

    def serve(self, request):
        host, _, path = request.get_uri().removeprefix("colleo://").partition("/")
        path = path.partition("?")[0].partition("#")[0]
        if (
            host == "app"
            and (m := re.fullmatch(r"pdf/(\d+)/(.+)", path))
            and self.teamwork.allowed(file := unquote(m[2]))
        ):
            # Drawing a page takes a moment: not here.
            return self.app.port.work(
                lambda: self.teamwork.pdf_page(file, int(m[1])),
                lambda png: self.answer(request, png or None, "image/png"),
            )
        self.answer(request, *self.resource(host, path))

    def answer(self, request, data, kind):
        if data is None:
            return request.finish_error(
                GLib.Error.new_literal(Gio.io_error_quark(), "not found", Gio.IOErrorEnum.NOT_FOUND)
            )
        headers = request.get_http_headers()
        spread = re.fullmatch(r"bytes=(\d+)-(\d*)", (headers and headers.get_one("Range")) or "")
        size = len(data)
        response = None
        if spread and int(spread[1]) < size:  # video asks for parts
            start, end = int(spread[1]), min(int(spread[2] or size - 1), size - 1)
            data = data[start : end + 1]
        stream = Gio.MemoryInputStream.new_from_bytes(GLib.Bytes.new(data))
        response = WebKit2.URISchemeResponse.new(stream, len(data))
        response.set_content_type(kind)
        extra = Soup.MessageHeaders.new(Soup.MessageHeadersType.RESPONSE)
        extra.append("Content-Security-Policy", CSP)
        extra.append("Accept-Ranges", "bytes")
        if spread and int(spread[1]) < size:
            response.set_status(206, None)
            extra.append("Content-Range", f"bytes {start}-{end}/{size}")
        response.set_http_headers(extra)
        request.finish_with_response(response)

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

    # ---- what the pages say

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
        view.page.call("words", self.word_message())
        if isinstance(view, Window):
            view.tell_frame()
        else:
            view.page.call("shift", *view.shift)
        self.push()
        if view in self.bars:
            view.take_keyboard()

    def ui_frame(self, view, does):
        if isinstance(view, Window) and view.framed:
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
            GLib.timeout_add(16, self.pip.dragged)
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

            GLib.timeout_add(16, follow)

    def ui_typing(self, _view):
        self.talk.take_keyboard()

    def ui_menu(self, view):
        self.fill_menu(self.menu_rows())
        self.pop_up(self.menu, view)

    def pop_up(self, menu, view):
        """At the pointer. The page's message comes after the click, which opens it."""
        at, corner = self.pointer(), view.window.get_window().get_origin()
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = at[0] - corner[1], at[1] - corner[2], 1, 1
        corners = Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_WEST
        self.show_menu(menu, view, spot, *corners)

    def show_menu(self, menu, view, spot, *corners):
        """The keys go to the menu, also when it opens from a window that never has them, and it closes when
        the user turns to another window: XWayland does not tell a menu about clicks on those."""
        lent = isinstance(view, Floating) and not view.window.get_accept_focus()
        if lent:
            view.take_keyboard()
        menu.popup_at_rect(view.window.get_window(), spot, *corners, view.page.pressed)

        def active():
            w = self.screen.get_active_window()
            return w and hash(w)

        def over(_menu):
            menu.disconnect(end)
            GLib.source_remove(watch)
            if lent:
                view.leave_keyboard()
                self.focus_back()

        there = []

        def look():
            there.append(active())
            if len(there) > 2 and there[-1] != there[1]:  # the first is before the menu had the keys
                menu.cancel()  # `over` ends this
            return True

        watch = GLib.timeout_add(200, look)
        end = menu.connect("deactivate", over)

    def ui_step_menu(self, view, id, first, last):  # noqa: A002
        """The menu of a step that waits: PlanViews.swift's contextMenu."""
        menu = Gtk.Menu()
        for name, does, on in (("Move up", -1, not first), ("Move down", 1, not last), ("Remove", 0, True)):
            item = Gtk.MenuItem(label=self.say(name), sensitive=on)
            item.connect("activate", lambda _i, does=does: view.page.call("stepMenu", id, does))
            menu.append(item)
        menu.show_all()
        menu.connect("selection-done", lambda m: idle(m.destroy))
        self.pop_up(menu, view)

    def ui_choose(self, view, rows, at):
        """A list to choose from as the system's own menu; the page hears the number of what was picked."""

        def fill(menu, rows):
            for r in rows:
                if r.get("line"):
                    item = Gtk.SeparatorMenuItem()
                elif "head" in r:
                    item = Gtk.MenuItem(label=r["head"], sensitive=False)
                elif "items" in r:
                    item = Gtk.MenuItem(label=r["title"])
                    item.set_submenu(fill(Gtk.Menu(), r["items"]))
                else:
                    item = (
                        Gtk.CheckMenuItem(label=r["title"], active=r["on"])
                        if r["on"]
                        else Gtk.MenuItem(label=r["title"])
                    )
                    item.connect("activate", lambda _i, n=r["n"]: view.page.call("chosen", n))
                menu.append(item)
            return menu

        menu = fill(Gtk.Menu(), rows)
        menu.show_all()
        menu.connect("selection-done", lambda m: idle(m.destroy))
        spot = Gdk.Rectangle()
        spot.x, spot.y, spot.width, spot.height = at
        self.show_menu(menu, view, spot, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST)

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

    def ui_draw_menu(self, view, id):  # noqa: A002
        """DrawOverlay.swift's menu of a drawing."""
        window = next((i["window"] for i in self.board.items if i["id"] == id), None)
        rows = [("Erase this drawing", lambda: self.board.drop(id))]
        if window:
            rows.append(("Erase drawings in this window", lambda: self.board.drop_window(window)))
        rows.append(("Erase all drawings", self.board.clear))
        menu = Gtk.Menu()
        for name, does in rows:
            item = Gtk.MenuItem(label=self.say(name))
            item.connect("activate", lambda _i, does=does: (does(), self.push_board()))
            menu.append(item)
        menu.show_all()
        menu.connect("selection-done", lambda m: idle(m.destroy))
        self.pop_up(menu, view)

    def ui_copy(self, _view, text):
        self.app.port.copy(text)

    def ui_link(self, _view, url):
        open_link(url)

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

    def ui_permission(self, _view, id):  # noqa: A002
        if id == "apps":
            self.here.allow_apps()
        elif id == "stop":
            self.here.install_stop_key(self.settings["open"], self.settings["stop"])
            self.app.reconnect()
        elif id == "microphone":
            subprocess.Popen(["gnome-control-center", "sound"], stderr=subprocess.DEVNULL)
        self.look_around()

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

    def ui_fit(self, view, h):
        """A window as tall as what it says."""
        room = Gdk.Display.get_default().get_monitor_at_window(view.window.get_window()).get_workarea().height - 8
        view.page.set_size_request(view.window.get_size()[0], min(int(h), room))

    def ui_update_back(self, _view):
        self.updates.ask_back()

    def ui_report(self, _view):
        s, app = self.settings, self.app
        account = models.provider(s["provider"])[2]
        keys = self.keyring.keys
        allowed = [(p["name"], "on" if p["ok"] else "off") for p in self.here.permissions(self.mics, words.Words())]
        facts = [
            ("App", self.version), ("System", platform.platform()),
            ("Desktop", f"{os.environ.get('XDG_CURRENT_DESKTOP', '')} on {os.environ.get('XDG_SESSION_TYPE', '')}, "
                        f"composited {self.screen.is_composited()}, stop key {self.stop_keys() or 'Esc twice'}"),
            ("WebKit", f"{WebKit2.get_major_version()}.{WebKit2.get_minor_version()}, language {self.say.code}"),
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

    # ---- what the pages show

    def changed(self):
        """Redraw once, after everything that is happening now."""
        if self.started and not self.queued:
            self.queued = True
            GLib.idle_add(self.push, priority=GLib.PRIORITY_DEFAULT_IDLE)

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
            GLib.source_remove(self.resting[0])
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

            self.resting = GLib.timeout_add(2200 if result else 140, go), result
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
            idle(view.window.destroy)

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
            team = {"unavailable": w("Colleagues need a newer Linux kernel.")}
        return {
            **self.app.settings_view(), "team": team, "login": self.here.autostart.exists(), "version": self.version,
            "languages": [[c, n] for c, n in words.NAMES], "microphones": self.mics, "apps": self.running_apps,
            "permissions": self.here.permissions(self.mics, w), "stopKey": self.stop_keys(),
            "reserved": self.reserved, "update": self.updates.view(), "reported": self.reported, "pane": "general", "disclosure": self.disclosure(), "sharing": self.sharing(), "sendsTo": self.sends_to(), "keyCheck": self.key_check,
            "qr": self.qr if code else None, "browser": self.browser.view(), "sandboxes": self.sandboxes.view(w),
            "screens": self.teamwork.screen_list(), "voices": self.voice_list, "sharedScreen": self.teamwork.unshared(), "teamProblem": self.app.team_problem and w(self.app.team_problem),
        }  # fmt: skip

    qr_code, qr = None, None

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

            idle(done)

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

    # ---- windows

    def follow_colors(self):
        """Dark with the desktop's own Dark style. GTK 3 only knows it from the name of the theme."""
        source = Gio.SettingsSchemaSource.get_default()
        schema = source and source.lookup("org.gnome.desktop.interface", True)
        if not (schema and schema.has_key("color-scheme")):
            return
        self.style = Gio.Settings.new("org.gnome.desktop.interface")

        def follow(*_):
            dark = self.style.get_string("color-scheme") == "prefer-dark"
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", dark)

        self.style.connect("changed::color-scheme", follow)
        follow()

    def open_window(self, name):
        if name == "dashboard" and self.teamwork.focus_dashboard_screen():
            return
        if name in self.windows:
            return self.windows[name].present()
        if name in team_windows.VIEWS:
            title, size, smallest = team_windows.VIEWS[name]
            view = self.windows[name] = Window(self, name, self.say(title), size, "team", smallest)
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
        self.windows[name] = Window(self, name, self.say(title), size)
        if name == "setup":
            self.app.act_step(self.settings["onboardingStep"] or "agent")

    def beside(self, view, other):
        """The chat next to the dashboard: right of it, else left, else over its right edge (AppWindows.place)."""
        (fx, fy), (width, _) = other.window.get_position(), other.window.get_size()
        display = Gdk.Display.get_default()
        a = display.get_monitor_at_window(other.window.get_window()).get_workarea()
        w = view.window.get_size()[0]
        x = fx + width + 12
        if x + w > a.x + a.width:
            x = fx - w - 12 if fx - w - 12 >= a.x else a.x + a.width - w
        view.window.move(x, fy)

    def open_team(self):
        """The phone app, here: everything a phone sees, on this computer."""
        if "team" in self.windows:
            return self.windows["team"].present()
        self.windows["team"] = Window(self, "team", self.say("Your team"), (1100, 760), "app")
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

    # ---- the team's page: the phone app, here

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

    # ---- the client and the brain

    def stop_keys(self):
        """What stops everything on a desktop that lets no app watch for Esc, as people read it; None elsewhere."""
        if self.here.needs_stop_key:
            return desktop.shown(self.here.stop_key or self.here.free_stop_key)
        if not desktop.wayland():
            return None
        return desktop.described(self.app.bound_keys.get("colleo-stop", "")) or desktop.shown(desktop.STOP_KEYS[0])

    def shortcuts(self):
        return [(k, self.settings[k]) for k in KEYS if self.settings[k]]

    def start_client(self):
        # A Wayland desktop asks the user about the shortcuts once. During the setup they wait for the first session.
        now = ["--now"] if desktop.wayland() and self.here.portal_shortcuts and self.settings["onboarded"] else []
        try:
            client = computer.Client(
                self.brain, self.shortcuts(),
                lambda e: idle(self.from_client, client, e), lambda err: idle(self.client_gone, client, err[0]), more=now,
            )  # fmt: skip
        except OSError as e:
            return self.app.show_problem(f"Colleo's client does not start: {e.strerror}")
        self.client = client

    def stop_client(self):
        """End the session at once; the client stays for its shortcuts."""
        if self.client:
            self.client.close()
            self.client = None
            self.start_client()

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
            Timer(10, lambda: self.client or self.start_client())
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
            idle(self.updates.brain, not why)
            idle(done, self.brain.url, why)

        threading.Thread(target=start, daemon=True).start()

    # ---- sound

    def microphone(self, on, why):
        if self.mic:
            self.mic.close()
            self.mic = None
        self.set_level(0)
        if not on:
            return

        self.heard_at = time.monotonic()
        if not self.listens:
            self.listens = GLib.timeout_add(500, self.check_sound)

        def heard(pcm):
            loud = computer.level(pcm)
            self.heard_at = time.monotonic()
            idle(self.set_level, loud)
            idle(self.send_audio, pcm)

        def failed():
            idle(self.app.set_state, "error", "Microphone unavailable")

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

    # ---- drawings, and where Colleo acts

    def draw(self, e):
        now = time.monotonic()
        if e.get("clear"):
            self.board.clear()
        elif "pause" in e:
            self.board.pause(e["pause"])
        elif "places" in e:
            self.board.follow({}, dict(e["places"]), self.display_at, now)
        elif "line" in e:
            k, goal, error = self.scale, None, None
            try:
                goal = self.board.line(e, self.display_at, now, self.window_at)
            except ink.Refused as why:
                error = str(why)
            if self.client:
                self.client.send({"op": "drawn", "cmd_id": e.get("cmd_id"), "error": error})
            if goal:
                self.ripple.go(goal[0] / k, goal[1] / k)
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
        area, k = self.everywhere(), self.scale

        def here(points, size=False):
            if points is None:
                return None
            x, y = points[0] / k - area.x, points[1] / k - area.y
            return [x, y, points[2] / k, points[3] / k] if size else [x, y]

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
            self.following = GLib.timeout_add(125, self.follow_windows)
        if self.board_timer:
            self.board_timer.cancel()
        self.board_timer = Timer(1, self.push_board) if fading else None

    def drew(self, kind, names, by):
        self.app.send("draw.event", kind=kind, ids=names[:32], by=by)

    def others(self):
        """The windows of other programs in view here, the front one first."""
        here = self.screen.get_current_desktop()
        for w in reversed(self.screen.get_window_stack() or []):
            kind = w.get_type_hint()
            if kind in (Gdk.WindowTypeHint.DESKTOP, Gdk.WindowTypeHint.DOCK) or w.get_xid() in self.ours():
                continue
            if w.get_desktop() in (here, 0xFFFFFFFF) and not hidden(w):
                yield w

    def window_at(self, x, y):
        k = self.scale
        for w in self.others():
            f = w.get_frame_extents()
            if f.x * k <= x < (f.x + f.width) * k and f.y * k <= y < (f.y + f.height) * k:
                return w.get_xid(), f.x * k, f.y * k
        return None

    def follow_windows(self):
        """Eight times a second while a window has drawings: they move with it, and go when it does."""
        now, before = time.monotonic(), len(self.board.items)
        if self.board.windows:
            places = {w.get_xid(): w.get_frame_extents() for w in self.others()}
            k = self.scale
            at = {i: (places[i].x * k, places[i].y * k) if i in places else None for i in self.board.windows}
            self.board.follow(at, {}, self.display_at, now)
        if len(self.board.items) != before or now in self.board.moved.values():
            self.push_board()
        self.board.settle(now)
        if self.board.windows or self.board.moved:
            return True
        self.following = 0
        return False

    def pressed_at(self, view):
        """Where the button went down: the pointer can be further by the time the page's word comes."""
        e = view.page.pressed
        return (e.button.x_root, e.button.y_root) if e else self.pointer()

    def pointer(self):
        _, x, y = Gdk.Display.get_default().get_default_seat().get_pointer().get_position()
        return x, y

    # ---- the app the user is in

    def button_down(self):
        seat = Gdk.Display.get_default().get_default_seat()
        _, _, _, mask = self.screen.get_root_window().get_device_position(seat.get_pointer())
        return bool(mask & Gdk.ModifierType.BUTTON1_MASK)

    def bring_forward(self, pid):
        """The window of that program, in front of the others and with the keyboard."""
        for w in reversed(self.screen.get_window_stack() or []):
            if w.get_xid() not in self.ours() and window_facts(w)[0] == pid:
                w.show()
                return w.focus(GdkX11.x11_get_server_time(self.hud.window.get_window()))

    def ours(self):
        all_ = [
            self.hud,
            self.talk,
            self.note,
            self.preview,
            self.hands,
            self.canvas,
            self.ripple.view,
            *self.bars,
            *self.windows.values(),
            *self.teamwork.pages_open(),
        ]
        return {v.window.get_window().get_xid(): v for v in all_ if v.window.get_window()}

    def active_window(self):
        """None while the user is in a Wayland window: GNOME then names a window of its own that no list has."""
        w = self.screen.get_active_window()
        listed = {k.get_xid() for k in self.screen.get_window_stack() or []}
        return w if w and (w.get_xid() in listed or w.get_xid() in self.ours()) else None

    def watch_front(self):
        w = self.active_window()
        if w and w.get_xid() not in self.ours():
            changed = not self.last_app or w.get_xid() != self.last_app.get_xid()
            if changed or self.last_pid != self.last_app_pid:  # they were in a Wayland window in between
                self.last_app = w
                self.last_app_pid, title = window_facts(w)
                self.last_pid, self.unseen = self.last_app_pid, False
                if title:
                    self.titles[self.last_pid] = title
                self.changed()
                self.name_apps()
        self.tell_windows()
        return self.started

    def front_app(self):
        """The app the user is in, or was in before one of our windows: (name, pid). None where the desktop does not say."""
        pid = self.last_pid
        if self.unseen or not pid or not os.path.exists(f"/proc/{pid}"):
            return None
        if pid not in self.app_names:
            self.app_names = {a["pid"]: a["name"] for a in computer.apps()}
        name = self.app_names.get(pid)
        return (name, pid) if name else None

    def hear_front(self):
        """Wayland tells no app which window is active; the accessibility bus says when one becomes it."""

        def activated(event):
            try:
                pid = event.source.get_process_id()
                name = computer.process_name(pid)
            except (GLib.Error, OSError):
                return
            if pid == os.getpid():
                return
            if name.startswith(computer.DESKTOP):
                was, self.asking = self.asking, pid if event.detail1 else 0
                self.changed()
                if was and not self.asking:
                    GLib.timeout_add(500, self.who_is_in_front)
                return
            if not event.detail1:
                if pid == self.last_pid:  # what comes to the front next mostly says so itself
                    GLib.timeout_add(500, self.who_is_in_front)
                return
            if self.asking or self.unseen or pid != self.last_pid:
                self.changed()  # the preview shows only what is behind that app
            self.asking, self.unseen = 0, False
            self.fronts += 1
            if pid != self.last_pid:
                self.last_pid = pid
                self.name_apps()

        self.listener = Atspi.EventListener.new(activated)
        self.listener.register("object:state-changed:active")

    def find_front(self, then, tries=5, until=None):
        """The app the user is in was there before Colleo and says nothing new: ask, and once more when none answers yet."""

        until = until or time.monotonic() + 120

        def again(left):
            GLib.timeout_add(400, lambda: self.find_front(then, left, until) and False)

        def covered():
            """The desktop's own dialog is before it, such as the one for the shortcuts."""
            return self.asking and os.path.exists(f"/proc/{self.asking}") and time.monotonic() < until

        if not self.last_pid and covered():
            return again(5)

        def asked():
            if self.last_pid or tries <= 1 and not covered():
                waiting, self.front_waits = self.front_waits or [], None
                for go in (then, *waiting):
                    go()
                return
            again(tries - 1)

        self.who_is_in_front(asked)

    def who_is_in_front(self, then=None):
        """The app the user was in is not the active one any more, and no other has said it is."""

        asked_at = self.fronts

        def known(apps):
            if self.fronts != asked_at or (self.asking and os.path.exists(f"/proc/{self.asking}")):
                return  # one has said so meanwhile, and this is older
            active = self.active_window()
            if active and active.get_xid() in self.ours():
                return  # the user is with Colleo; the app is still the one from before
            pids = [a["pid"] for a in apps if a.get("active")]
            was, self.unseen = self.unseen, not pids and not active
            if was != self.unseen or (pids and self.last_pid not in pids):
                self.changed()
            if pids and self.last_pid not in pids:
                self.last_pid = pids[0]
                self.name_apps()

        def heard(apps):
            known(apps)
            if then:
                then()

        def look():
            apps = []
            try:
                apps = computer.apps()
            finally:
                idle(heard, apps)

        threading.Thread(target=look, daemon=True).start()

    def name_apps(self, then=None):
        """Ask on a thread: the list asks every open app, this one too, and that has to answer meanwhile."""

        def known(names):
            self.app_names = names
            if then:
                then()

        def look():
            idle(known, {a["pid"]: a["name"] for a in computer.apps()})

        threading.Thread(target=look, daemon=True).start()

    def focus_back(self):
        """The keyboard returns to the app the user was in."""
        w = self.last_app
        self.hud.leave_keyboard()
        self.talk.leave_keyboard()
        active = self.active_window()
        ours = {v.window.get_window().get_xid(): v for v in self.floats() if getattr(v, "kept", False)}
        view = ours.get(active.get_xid()) if active else None
        if view and desktop.wayland():
            if view.shown:
                view.give_keyboard_back()
        elif view and w:
            w.focus(GdkX11.x11_get_server_time(self.hud.window.get_window()))

    def floats(self):
        """Our windows that float above the others."""
        own = (self.hud, self.talk, self.note, self.preview, self.hands, self.canvas)
        return (*own, *self.bars, *self.teamwork.pages_open(floating=True))

    def tell_windows(self):
        """Where our own windows are, so the client never takes a click on them for one of the user's in an app."""
        if not self.started or not self.client:
            return
        rects = [r for v in self.floats() if not v.through for r in v.screen_rects()]
        # The plan's note lets every click through to the app behind it, Colleo's too.
        past = [r for v in self.floats() if v.through for r in v.screen_rects()]
        k = self.scale
        for v in [*self.windows.values(), *(v for _, v in self.teamwork.filled.values())]:
            gdk = v.window.get_window()
            if gdk and not gdk.get_state() & Gdk.WindowState.ICONIFIED:
                (x, y), (w, h) = v.window.get_position(), v.window.get_size()  # without the shadow around it
                rects.append([x * k, y * k, w * k, h * k])
        active = self.active_window()
        focused = bool(active and active.get_xid() in self.ours())
        seen = [[r[0] - 2, r[1] - 2, r[2] + 4, r[3] + 14] for r in rects + past]  # with their shadow
        told = (rects, focused, [] if self.settings["seeColleo"] else seen, self.teamwork.reserved())
        if told == self.told:
            return
        ops = [{"op": "windows", "rects": rects, "focused": focused, "hide": told[2]}]
        if not self.told or self.told[3] != told[3]:
            ops.append({"op": "screens", "reserved": told[3]})
        self.told = told
        for op in ops:
            self.send(op)
            self.teamwork.tell(op)

    told = None

    # ---- the tray and notifications

    def make_tray(self):
        self.menu = Gtk.Menu()
        self.tray = None
        try:
            gi.require_version("AyatanaAppIndicator3", "0.1")
            from gi.repository import AyatanaAppIndicator3 as Tray
        except (ValueError, ImportError):
            return
        self.tray = Tray.Indicator.new_with_path(
            APP_ID, "colleo-auto-symbolic", Tray.IndicatorCategory.APPLICATION_STATUS, str(UI / "tray")
        )
        self.tray.set_title("Colleo")
        self.tray.set_status(Tray.IndicatorStatus.ACTIVE)
        self.tray.connect("connection-changed", lambda *_: self.changed())

    def set_tray(self, v):
        busy = v["orb"] in ("listening", "thinking", "working", "waiting")
        rows, tip = self.menu_rows(), self.tray_words(v["orb"])
        icon = "colleo-asks-symbolic" if self.settings["confirmRisky"] else "colleo-auto-symbolic"
        icon = "colleo-working" if busy else icon
        now = ([r and r[0] for r in rows], tip, icon)
        if now != self.tray_state:
            self.tray_state = now
            self.fill_menu(rows)
            if self.tray:
                self.tray.set_icon_full(icon, tip)
                self.tray.set_title(tip)
                self.tray.set_menu(self.menu)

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

    def fill_menu(self, rows):
        for child in self.menu.get_children():
            self.menu.remove(child)
        for row in rows:
            item = Gtk.MenuItem(label=row[0]) if row else Gtk.SeparatorMenuItem()
            if row:
                item.connect("activate", lambda _i, fn=row[1]: fn())
            self.menu.append(item)
        self.menu.show_all()

    def notify(self, title, text):
        n = Gio.Notification.new(title)
        n.set_body(text)
        n.set_icon(Gio.ThemedIcon.new(APP_ID))
        self.send_notification(None, n)

    # ---- the end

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


def hidden(gdk_window):
    """Minimized. (Gdk.property_get cannot be called from Python.)"""
    ptr, size = ctypes.c_void_p, ctypes.c_ulong
    gdk = ctypes.CDLL("libgdk-3.so.0")
    gdk.gdk_atom_intern.restype = ptr
    gdk.gdk_property_get.argtypes = [ptr, ptr, ptr, size, size, ctypes.c_int, ptr, ptr, ptr, ptr]
    glib = ctypes.CDLL("libglib-2.0.so.0")
    glib.g_free.argtypes = [ptr]
    count, data = ctypes.c_int(), ptr()
    state, kind, wanted = (gdk.gdk_atom_intern(n, 0) for n in (b"_NET_WM_STATE", b"ATOM", b"_NET_WM_STATE_HIDDEN"))
    Gdk.error_trap_push()  # it may be gone by now
    there = gdk.gdk_property_get(
        hash(gdk_window), state, kind, 0, 1024, 0, None, None, ctypes.byref(count), ctypes.byref(data)
    )
    Gdk.error_trap_pop_ignored()
    if not there:
        return False
    states = ctypes.cast(data, ctypes.POINTER(ptr))[: count.value // ctypes.sizeof(ptr)]
    glib.g_free(data)
    return wanted in states


def window_facts(gdk_window):
    """Whose window someone else's is: the process, and the name its launcher shows (or None)."""
    out = subprocess.run(
        ["xprop", "-id", str(gdk_window.get_xid()), "_NET_WM_PID", "_GTK_APPLICATION_ID", "WM_CLASS"],
        capture_output=True, text=True, timeout=2,
    ).stdout  # fmt: skip
    pid = re.search(r"_NET_WM_PID.*= (\d+)", out)
    for name in re.findall(r'"([^"/]+)"', out):
        for entry in (name, name.lower()):
            try:
                return int(pid[1]) if pid else 0, Gio.DesktopAppInfo.new(entry + ".desktop").get_display_name()
            except TypeError:  # there is no such launcher
                continue
    return int(pid[1]) if pid else 0, None


def read_version():
    init = Path(ink.brain_module("commands").__file__).parent / "__init__.py"
    m = re.search(r'__version__ = "([^"]+)"', init.read_text(encoding="utf-8"))
    return m[1] if m else "0"


if __name__ == "__main__":
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Colleo")
    ui = Ui()
    # Ctrl+C and the session's end: release what is held, stop the brain.
    for sig in (2, 15):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, lambda: (ui.finish() if ui.started else ui.quit()) or False)
    sys.exit(ui.run(sys.argv))
