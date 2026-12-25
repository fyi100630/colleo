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
import os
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
import ink  # noqa: E402
import models  # noqa: E402
import preview  # noqa: E402
import shared  # noqa: E402
import store  # noqa: E402
import team_windows  # noqa: E402
import updates  # noqa: E402

# Shared graphics buffers give black windows with NVIDIA's driver. The way around them that WebKit
# before 2.52 has (Ubuntu 22.04) never clears a see-through page: every shadow grows into a black box.
os.environ.setdefault(
    "WEBKIT_DISABLE_DMABUF_RENDERER" if WebKit2.get_minor_version() >= 52 else "WEBKIT_DMABUF_RENDERER_FORCE_SHM", "1"
)

APP_ID = desktop.APP_ID
SHARE_KEPT = Path.home() / ".colleo/desktop-share.json"


def idle(fn, *args):
    """Run on the main loop, from any thread."""

    def once():
        fn(*args)
        return False

    GLib.idle_add(once)


# How much closer Inter's letters stand than they are drawn, so that a text is as wide as with the Mac's SF Pro:
# measured on pictures of the Mac app, for each font size, for the regular weight. The heavier ones need WIDER more.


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


REACH = cairo.RectangleInt(-16000, -16000, 32000, 32000)


class Floating:
    """A see-through window above the others that takes clicks only where the page has something."""

    def __init__(self, ui, page, part, size, focusable=False, through=False):
        self.ui, self.part = ui, part
        self.through = through  # only to look at: every click goes to what is behind it
        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL if focusable else Gtk.WindowType.POPUP)
        w = self.window
        w.set_title(ui.say(shared.TITLES.get(part, "Colleo")))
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
            w.set_opacity(first + (on - first) * shared.ease(part, on))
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
        # X counts to 32767: parts further out than that would end the whole app with a BadMatch.
        region.intersect(REACH)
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
            solid.intersect(REACH)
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


def rounded(x, y, w, h, r):
    """A rounded rectangle as rows of boxes."""
    r = min(r, w // 2, h // 2)
    for i in range(r):
        cut = r - int((r * r - (r - i - 0.5) ** 2) ** 0.5)
        yield x + cut, y + i, w - 2 * cut, 1
        yield x + cut, y + h - 1 - i, w - 2 * cut, 1
    yield x, y + r, w, h - 2 * r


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


class Port(shared.Port):
    def asks_for_pointer(self):
        return desktop.wayland()

    def front_unseen(self):
        pid = self.ui.last_pid
        nameless = pid and os.path.exists(f"/proc/{pid}") and not self.ui.front_app()
        return self.ui.unseen or bool(nameless)

    def typing(self):
        active = self.ui.active_window()
        return bool(active and active.get_xid() == self.ui.hud.window.get_window().get_xid())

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


class Ui(shared.Shared, Gtk.Application):
    own_screen_here = True

    def share_kept(self):
        return SHARE_KEPT.exists()

    def ui_share_again(self, _view):
        """The client keeps what the desktop's share dialog was told to remember (remembered.rs)."""
        SHARE_KEPT.unlink(missing_ok=True)
        self.app.reconnect()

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
        self.version = ink.brain_module("commands") and shared.read_version()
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
        self.hud = Floating(self, "hud", "", shared.BAR, focusable=True)
        self.talk = Floating(self, "dialogue", "", shared.TALK, focusable=True)
        self.note = Floating(self, "draw", "note", shared.NOTE, through=True)
        self.preview = Floating(self, "draw", "preview", [n + 2 * preview.EDGE for n in preview.SMALL], focusable=True)
        self.pip = preview.Preview(self, self.preview)
        self.hands = Floating(self, "draw", "hands", shared.HANDS)
        area = (
            Gdk.Display.get_default().get_primary_monitor() or Gdk.Display.get_default().get_monitor(0)
        ).get_geometry()
        self.canvas = Floating(self, "draw", "draw", (area.width, area.height))
        self.ripple = shared.Ripple(self)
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

    every, unschedule = staticmethod(GLib.timeout_add), staticmethod(GLib.source_remove)
    timer, open_link = Timer, staticmethod(open_link)

    @staticmethod
    def when_idle(fn):
        """After everything that is happening now."""
        GLib.idle_add(fn, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def window(self, *args):
        return Window(self, *args)

    def to_ui(self, x, y):
        return x / self.scale, y / self.scale

    def system_facts(self):
        kind = f"{os.environ.get('XDG_CURRENT_DESKTOP', '')} on {os.environ.get('XDG_SESSION_TYPE', '')}"
        return [
            ("Desktop", f"{kind}, composited {self.screen.is_composited()}, stop key {self.stop_keys() or 'Esc twice'}"),
            ("WebKit", f"{WebKit2.get_major_version()}.{WebKit2.get_minor_version()}, language {self.say.code}"),
        ]  # fmt: skip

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

    def area_at(self, x, y):
        """The free part of the display that has this point."""
        display = Gdk.Display.get_default()
        for i in range(display.get_n_monitors()):
            m = display.get_monitor(i)
            g = m.get_geometry()
            if g.x <= x < g.x + g.width and g.y <= y < g.y + g.height:
                return m.get_workarea()
        return self.work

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
        extra.append("Content-Security-Policy", shared.CSP)
        extra.append("Accept-Ranges", "bytes")
        if spread and int(spread[1]) < size:
            response.set_status(206, None)
            extra.append("Content-Range", f"bytes {start}-{end}/{size}")
        response.set_http_headers(extra)
        request.finish_with_response(response)

    # ---- what the pages say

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

    def ui_permission(self, _view, id):  # noqa: A002
        if id == "apps":
            self.here.allow_apps()
        elif id == "stop":
            self.here.install_stop_key(self.settings["open"], self.settings["stop"])
            self.app.reconnect()
        elif id == "microphone":
            subprocess.Popen(["gnome-control-center", "sound"], stderr=subprocess.DEVNULL)
        self.look_around()

    def ui_fit(self, view, h):
        """A window as tall as what it says."""
        room = Gdk.Display.get_default().get_monitor_at_window(view.window.get_window()).get_workarea().height - 8
        view.page.set_size_request(view.window.get_size()[0], min(int(h), room))

    # ---- what the pages show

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

    # ---- the team's page: the phone app, here

    # ---- the client and the brain

    def stop_keys(self):
        """What stops everything on a desktop that lets no app watch for Esc, as people read it; None elsewhere."""
        if self.here.needs_stop_key:
            return desktop.shown(self.here.stop_key or self.here.free_stop_key)
        if not desktop.wayland():
            return None
        return desktop.described(self.app.bound_keys.get("colleo-stop", "")) or desktop.shown(desktop.STOP_KEYS[0])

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

    # ---- sound

    # ---- drawings, and where Colleo acts

    def others(self):
        """The windows of other programs in view here, the front one first."""
        here = self.screen.get_current_desktop()
        for w in reversed(self.screen.get_window_stack() or []):
            kind = w.get_type_hint()
            if kind in (Gdk.WindowTypeHint.DESKTOP, Gdk.WindowTypeHint.DOCK) or w.get_xid() in self.ours():
                continue
            if w.get_desktop() in (here, 0xFFFFFFFF) and not hidden(w):
                yield w

    def places(self):
        k = self.scale
        for w in self.others():
            f = w.get_frame_extents()
            yield w.get_xid(), [f.x * k, f.y * k, f.width * k, f.height * k]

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
            APP_ID, "colleo-auto-symbolic", Tray.IndicatorCategory.APPLICATION_STATUS, str(shared.UI / "tray")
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


if __name__ == "__main__":
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("Colleo")
    ui = Ui()
    # Ctrl+C and the session's end: release what is held, stop the brain.
    for sig in (2, 15):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, sig, lambda: (ui.finish() if ui.started else ui.quit()) or False)
    sys.exit(ui.run(sys.argv))
